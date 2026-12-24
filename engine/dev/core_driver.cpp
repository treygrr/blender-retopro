// SPDX-License-Identifier: MIT
// Core-only driver: the forked core behind retopro::CoreSession, without the command-line wrapper.
// It keeps the command line and the files of the feasibility study's driver (prototypes/framefield-guidance/driver.cpp),
// so that the study's measure.py runs on its output unchanged.
//
//   core_driver in.obj strokes|- <out> [key=value ...]
//
// writes <out>_quad.obj (the result) and <out>_iso.obj (the working mesh) and prints one line of counts.
//
// Keys, with their defaults:
//   quads=2000        wanted quads; the working mesh gets twice as many triangles
//   adapt=0           adaptivity, 0..1
//   aniso=0           anisotropy, 0..1
//   sharp=60          sharp edge angle in degrees
//   smoothn=0         smooth normal angle in degrees
//   scaling=1         quad edge relative to the working edge
//   strength=0.8      global guide strength, 0..1
//   keep=1            1 keeps real openings open, 0 fills them when they have at most 65 edges
//   cut=nx,ny,nz,d    cut plane n.p = d; loops on it are never filled
//   radius=R          replaces the radius of every flow and loop stroke, in mesh units
//   edges=E           replaces it by E nominal quad edges, E * sqrt(area / quads); the addon sends 5
//   sizing=x,y,z,R,m  adds a density stroke: a dot at x,y,z with radius R and size multiplier m
//   threads=0         worker threads, 0 is all cores
//   repeat=1          solve this many times; fails with exit 5 unless all results are identical
//   warm=0            1: solve once with other settings first, and build the working mesh twice. The files must then be
//                     the same as without it (a repeated solve equals a fresh one)
//   tris=T            triangles of the working mesh, instead of twice the quads
//   fit=0             K > 0: fit the face count like the wrapper does (ARCHITECTURE section 10.5): start at scaling 0.88,
//                     solve up to K times, stop within 8% of quads. scaling= is then ignored
//   norm=0            1: centre the mesh and scale its longest side to 2 before the core sees it, as the wrapper does;
//                     strokes, radii and the cut plane follow, and the files are written in the units of the input
//   progress=0        1: print every progress call to stderr
//   islands=0         1: print one line per island of the input
//
// Every run checks the progress calls: within 0..1 and never going back inside one call of the core (exit 7).
//
// Stroke file, one block per stroke:
//   S <kind> <weight> <radius> <closed> <points> [<strength>]
//   x y z [nx ny nz]            one line per point; the normal is optional
// kind is flow, loop or density. For flow and loop, weight is the stroke's strength 0..1. For density, weight is the size
// multiplier and the optional last number is the strength.
//
// Exit codes: 0 result written, 1 no faces, 2 usage, 3 unreadable input, 4 cannot write, 5 repeated solves differ,
// 6 exception, 7 a progress call was out of order.
#include <retopro/core_api.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <vector>

using retopro::CoreStroke;
using retopro::Faces;
using retopro::StrokeKind;
using retopro::Vec3;

namespace {

bool readObj(const char* path, std::vector<Vec3>* vertices, Faces* faces)
{
    std::ifstream in(path);
    if (!in)
        return false;
    std::string line, word;
    while (std::getline(in, line)) {
        std::istringstream row(line);
        word.clear();
        row >> word;
        if (word == "v") {
            double x, y, z;
            if (!(row >> x >> y >> z))
                return false;
            vertices->push_back(Vec3(x, y, z));
        } else if (word == "f") {
            std::vector<size_t> face;
            while (row >> word) {
                const long index = std::strtol(word.c_str(), nullptr, 10);
                if (index < 1 || (size_t)index > vertices->size())
                    return false;
                face.push_back((size_t)index - 1);
            }
            for (size_t i = 2; i < face.size(); ++i)
                faces->push_back({ face[0], face[i - 1], face[i] });
        }
    }
    return !faces->empty();
}

// 17 significant digits: the text holds the exact doubles, so equal files mean equal results.
bool writeObj(const std::string& path, const std::vector<Vec3>& vertices, const Faces& faces)
{
    FILE* file = std::fopen(path.c_str(), "wb");
    if (nullptr == file)
        return false;
    for (const auto& v : vertices)
        std::fprintf(file, "v %.17g %.17g %.17g\n", v.x(), v.y(), v.z());
    for (const auto& face : faces) {
        std::fputc('f', file);
        for (size_t index : face)
            std::fprintf(file, " %zu", index + 1);
        std::fputc('\n', file);
    }
    const bool failed = 0 != std::ferror(file);
    return 0 == std::fclose(file) && !failed;
}

bool readStrokes(const char* path, std::vector<CoreStroke>* strokes, std::string* problem)
{
    std::ifstream in(path);
    if (!in) {
        *problem = "cannot open it";
        return false;
    }
    std::string line;
    size_t lineNumber = 0;
    const auto fail = [&](const char* text) {
        *problem = std::string(text) + " in line " + std::to_string(lineNumber);
        return false;
    };
    while (std::getline(in, line)) {
        ++lineNumber;
        if (line.find_first_not_of(" \t\r") == std::string::npos)
            continue;
        std::istringstream head(line);
        std::string tag, kind;
        double weight = 0.0, radius = 0.0, strength = 1.0;
        long closed = 0, count = 0;
        if (!(head >> tag >> kind >> weight >> radius >> closed >> count) || tag != "S" || count < 0)
            return fail("expected 'S kind weight radius closed points'");
        CoreStroke stroke;
        if (kind == "flow" || kind == "loop") {
            stroke.kind = kind == "flow" ? StrokeKind::Flow : StrokeKind::Loop;
            stroke.strength = weight < 0.0 ? 0.0 : weight > 1.0 ? 1.0 : weight;
        } else if (kind == "density") {
            stroke.kind = StrokeKind::Density;
            stroke.sizeMultiplier = weight;
            if (head >> strength)
                stroke.strength = strength < 0.0 ? 0.0 : strength > 1.0 ? 1.0 : strength;
        } else {
            return fail("unknown stroke kind");
        }
        stroke.radius = radius;
        stroke.closed = 0 != closed;
        for (long i = 0; i < count; ++i) {
            if (!std::getline(in, line))
                return fail("the file ends inside a stroke");
            ++lineNumber;
            std::istringstream row(line);
            double x, y, z, nx = 0.0, ny = 0.0, nz = 0.0;
            if (!(row >> x >> y >> z))
                return fail("expected 'x y z'");
            if (row >> nx) {
                if (!(row >> ny >> nz))
                    return fail("expected 'x y z nx ny nz'");
            }
            stroke.points.push_back(Vec3(x, y, z));
            stroke.normals.push_back(Vec3(nx, ny, nz));
        }
        strokes->push_back(std::move(stroke));
    }
    return true;
}

double meshArea(const std::vector<Vec3>& vertices, const Faces& triangles)
{
    double area = 0.0;
    for (const auto& t : triangles)
        area += Vec3::area(vertices[t[0]], vertices[t[1]], vertices[t[2]]);
    return area;
}

bool sameResult(const retopro::SolveResult& a, const retopro::SolveResult& b)
{
    if (a.faces != b.faces || a.vertices.size() != b.vertices.size())
        return false;
    for (size_t i = 0; i < a.vertices.size(); ++i)
        if (a.vertices[i].x() != b.vertices[i].x() || a.vertices[i].y() != b.vertices[i].y() || a.vertices[i].z() != b.vertices[i].z())
            return false;
    return true;
}

int usage()
{
    std::cerr << "usage: core_driver in.obj strokes|- <out> [key=value ...]\n"
                 "       core_driver --selftest\n"
                 "  keys: quads adapt aniso sharp smoothn scaling strength keep cut radius edges sizing threads repeat warm\n"
                 "        tris fit norm progress islands\n";
    return 2;
}

}

int main(int argc, char** argv)
{
#ifdef __APPLE__
    setenv("VECLIB_MAXIMUM_THREADS", "1", 1);   // multithreaded Accelerate makes results vary
#endif
    if (2 == argc && 0 == std::strcmp(argv[1], "--selftest")) {
        const std::string failed = retopro::selfTest();
        std::cout << (failed.empty() ? "selftest ok\n" : "selftest failed:\n" + failed);
        return failed.empty() ? 0 : 1;
    }
    if (argc < 4)
        return usage();

    double quads = 2000, radius = -1.0, edges = -1.0, tris = 0.0;
    size_t threads = 0, repeat = 1, fit = 0;
    bool warm = false, normalise = false, showProgress = false, showIslands = false;
    retopro::WorkingParams working;
    working.adaptivity = 0.0;
    working.sharpDegrees = 60.0;
    retopro::SolveParams solve;
    std::vector<CoreStroke> strokes;

    if (0 != std::strcmp(argv[2], "-")) {
        std::string problem;
        if (!readStrokes(argv[2], &strokes, &problem)) {
            std::cerr << "cannot read " << argv[2] << ": " << problem << "\n";
            return 3;
        }
    }
    for (int i = 4; i < argc; ++i) {
        const std::string argument = argv[i];
        const size_t equals = argument.find('=');
        if (equals == std::string::npos || equals + 1 >= argument.size()) {
            std::cerr << "bad argument " << argument << "\n";
            return usage();
        }
        const std::string key = argument.substr(0, equals);
        const char* text = argument.c_str() + equals + 1;
        const double value = std::atof(text);
        if (key == "quads")
            quads = value;
        else if (key == "adapt")
            working.adaptivity = value;
        else if (key == "aniso")
            solve.anisotropy = value;
        else if (key == "sharp")
            working.sharpDegrees = value;
        else if (key == "smoothn")
            working.smoothNormalDegrees = value;
        else if (key == "scaling")
            solve.scaling = value;
        else if (key == "strength")
            solve.guideStrength = value;
        else if (key == "keep")
            solve.keepOpenings = 0.0 != value;
        else if (key == "cut") {
            if (4 != std::sscanf(text, "%lf,%lf,%lf,%lf", &solve.cutPlane[0], &solve.cutPlane[1], &solve.cutPlane[2], &solve.cutPlane[3])) {
                std::cerr << "cut needs nx,ny,nz,d\n";
                return usage();
            }
            solve.hasCutPlane = true;
        } else if (key == "radius")
            radius = value;
        else if (key == "edges")
            edges = value;
        else if (key == "sizing") {
            double x, y, z, r, m;
            if (5 != std::sscanf(text, "%lf,%lf,%lf,%lf,%lf", &x, &y, &z, &r, &m)) {
                std::cerr << "sizing needs x,y,z,R,m\n";
                return usage();
            }
            CoreStroke dot;
            dot.kind = StrokeKind::Density;
            dot.radius = r;
            dot.sizeMultiplier = m;
            dot.points = { Vec3(x, y, z), Vec3(x, y, z) };
            dot.normals = { Vec3(), Vec3() };
            strokes.push_back(dot);
        } else if (key == "threads")
            threads = (size_t)value;
        else if (key == "repeat")
            repeat = value < 1.0 ? 1 : (size_t)value;
        else if (key == "warm")
            warm = 0.0 != value;
        else if (key == "tris")
            tris = value;
        else if (key == "fit")
            fit = value < 0.0 ? 0 : (size_t)value;
        else if (key == "norm")
            normalise = 0.0 != value;
        else if (key == "progress")
            showProgress = 0.0 != value;
        else if (key == "islands")
            showIslands = 0.0 != value;
        else {
            std::cerr << "bad key " << key << "\n";
            return usage();
        }
    }
    if (!(quads >= 1.0)) {
        std::cerr << "quads must be at least 1\n";
        return usage();
    }

    std::vector<Vec3> vertices;
    Faces triangles;
    if (!readObj(argv[1], &vertices, &triangles)) {
        std::cerr << "cannot read " << argv[1] << "\n";
        return 3;
    }
    if (edges >= 0.0)
        radius = edges * std::sqrt(meshArea(vertices, triangles) / quads);
    if (radius >= 0.0)
        for (auto& stroke : strokes)
            if (stroke.kind != StrokeKind::Density)
                stroke.radius = radius;

    // The wrapper hands the core a mesh whose bounding box is centred and 2 long on its longest side.
    Vec3 centre;
    double unit = 1.0;
    if (normalise) {
        Vec3 lower = vertices[triangles[0][0]], upper = lower;
        for (const auto& triangle : triangles)
            for (size_t index : triangle)
                for (size_t axis = 0; axis < 3; ++axis) {
                    lower[axis] = std::min(lower[axis], vertices[index][axis]);
                    upper[axis] = std::max(upper[axis], vertices[index][axis]);
                }
        centre = (lower + upper) / 2.0;
        const double longest = std::max(upper.x() - lower.x(), std::max(upper.y() - lower.y(), upper.z() - lower.z()));
        if (longest > 0.0)
            unit = longest / 2.0;
        for (auto& vertex : vertices)
            vertex = (vertex - centre) / unit;
        for (auto& stroke : strokes) {
            stroke.radius /= unit;
            for (auto& point : stroke.points)
                point = (point - centre) / unit;
        }
        if (solve.hasCutPlane) {
            // n.p = d for p = centre + unit * q is n.q = (d - n.centre) / unit.
            const Vec3 normal(solve.cutPlane[0], solve.cutPlane[1], solve.cutPlane[2]);
            solve.cutPlane[3] = (solve.cutPlane[3] - Vec3::dotProduct(normal, centre)) / unit;
        }
    }
    const auto toInputUnits = [&](std::vector<Vec3>* points) {
        if (normalise)
            for (auto& point : *points)
                point = centre + point * unit;
    };

    try {
        retopro::CoreSession::setThreadCount(threads);
        retopro::CoreSession session(std::move(vertices), std::move(triangles), std::move(strokes));
        // Each call of the core counts from 0 to 1 and never back.
        double lastFraction = 0.0;
        bool progressInOrder = true;
        session.setProgress([&](double fraction, const char* message) {
            if (!(fraction >= 0.0 && fraction <= 1.0) || fraction < lastFraction || nullptr == message)
                progressInOrder = false;
            lastFraction = fraction;
            if (showProgress)
                std::fprintf(stderr, "progress %.3f %s\n", fraction, nullptr == message ? "(null)" : message);
        });
        const auto build = [&](const retopro::WorkingParams& params) {
            lastFraction = 0.0;
            session.buildWorkingMesh(params);
        };
        const auto run = [&](const retopro::SolveParams& params, retopro::SolveResult* out) {
            lastFraction = 0.0;
            session.solve(params, out);
        };
        working.targetTriangles = (size_t)(tris > 0.0 ? tris : 2.0 * quads);
        retopro::SolveResult result;
        size_t solves = 1;
        if (fit > 0) {
            // The count fitting of the wrapper (engine/cli/fit.cpp), without its coverage test.
            const double firstScaling = 0.88, tolerance = 0.08;
            double triangleTarget = (double)working.targetTriangles;
            size_t rebuilds = 0;
            bool found = false;
            double bestMiss = 0.0;
            retopro::SolveParams bestSolve = solve;
            retopro::WorkingParams bestWorking = working;
            solve.scaling = firstScaling;
            build(working);
            for (size_t i = 1; i <= fit; ++i) {
                run(solve, &result);
                solves = i;
                const double faces = (double)result.faces.size();
                if (faces > 0.0) {
                    const double miss = std::fabs(std::log(faces / quads));
                    if (!found || miss < bestMiss) {
                        found = true;
                        bestMiss = miss;
                        bestSolve = solve;
                        bestWorking = working;
                    }
                }
                if ((faces > 0.0 && std::fabs(faces / quads - 1.0) <= tolerance) || i == fit)
                    break;
                solve.scaling *= std::min(2.0, std::max(0.5, std::sqrt(faces / quads)));
                if ((solve.scaling < 0.6 || solve.scaling > 1.6) && rebuilds < 2) {
                    const double ratio = firstScaling / solve.scaling;
                    triangleTarget = std::max(8.0, triangleTarget * ratio * ratio);
                    solve.scaling = firstScaling;
                    ++rebuilds;
                    working.targetTriangles = (size_t)std::llround(triangleTarget);
                    build(working);
                }
            }
            // The last solve is not always the best one. Solving the best again also shows that a solve can be repeated.
            if (found && (bestSolve.scaling != solve.scaling || bestWorking.targetTriangles != working.targetTriangles)) {
                if (bestWorking.targetTriangles != working.targetTriangles) {
                    working = bestWorking;
                    build(working);
                }
                solve = bestSolve;
                run(solve, &result);
            }
        } else if (warm) {
            // Everything a wrapper may do before the solve that counts: another working mesh, other solve settings.
            retopro::WorkingParams other = working;
            other.targetTriangles = working.targetTriangles * 3 / 2 + 1;
            other.adaptivity = working.adaptivity > 0.5 ? 0.0 : 1.0;
            build(other);
            run(solve, &result);
            build(working);
            retopro::SolveParams first = solve;
            first.scaling = solve.scaling * 1.3;
            first.anisotropy = solve.anisotropy > 0.5 ? 0.0 : 1.0;
            first.guideStrength = solve.guideStrength > 0.5 ? 0.3 : 1.0;
            first.keepOpenings = !solve.keepOpenings;
            run(first, &result);
            run(solve, &result);
        } else {
            build(working);
            run(solve, &result);
        }
        for (size_t i = 1; i < repeat; ++i) {
            retopro::SolveResult again;
            run(solve, &again);
            if (!sameResult(result, again)) {
                std::cerr << "solve " << (i + 1) << " differs from the first one\n";
                return 5;
            }
        }
        std::vector<Vec3> isoVertices;
        Faces isoTriangles;
        session.workingMesh(&isoVertices, &isoTriangles);
        toInputUnits(&result.vertices);
        toInputUnits(&isoVertices);
        const std::string out = argv[3];
        if (!writeObj(out + "_quad.obj", result.vertices, result.faces) || !writeObj(out + "_iso.obj", isoVertices, isoTriangles)) {
            std::cerr << "cannot write " << out << "_*.obj\n";
            return 4;
        }
        size_t quadFaces = 0, failedIslands = 0;
        for (const auto& face : result.faces)
            quadFaces += 4 == face.size();
        for (const auto& island : result.islands)
            failedIslands += island.failed;
        std::printf("ok=%d iso_tris=%zu faces=%zu quads=%zu islands=%zu failed=%zu edge=%.9g caps=%u scaling=%.9g solves=%zu\n",
            result.faces.empty() ? 0 : 1, session.workingTriangleCount(), result.faces.size(), quadFaces,
            result.islands.size(), failedIslands, session.workingEdgeLength() * unit, retopro::CoreSession::capabilities(),
            solve.scaling, solves);
        if (showIslands)
            for (size_t i = 0; i < result.islands.size(); ++i) {
                const retopro::IslandInfo& island = result.islands[i];
                std::printf("island %zu input_tris=%zu iso_tris=%zu faces=%zu area=%.9g failed=%d message=%s\n", i,
                    island.inputTriangles, island.workingTriangles, island.outputFaces, island.inputArea * unit * unit,
                    island.failed ? 1 : 0, island.message.c_str());
            }
        if (!progressInOrder) {
            std::cerr << "a progress call was outside 0..1 or went back\n";
            return 7;
        }
        return result.faces.empty() ? 1 : 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << "\n";
        return 6;
    }
}

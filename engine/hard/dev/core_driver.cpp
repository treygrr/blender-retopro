// SPDX-License-Identifier: MIT
// Core-only driver: the study's driver (prototypes/framefield-guidance/driver.cpp) on top of CoreSession.
//
//   core_driver in.obj strokes|- <out> [key=value ...]      writes <out>_quad.obj and <out>_iso.obj
//
// Strokes file, text, as in the study, so that its measure.py reads the same file:
//   S <kind> <weight> <radius> <closed 0|1> <npts>       kind: flow, loop or density
//   x y z                                                npts rows
// For flow and loop the weight column is the stroke strength (0..1). For density it is the size multiplier and the
// strength is 1. After the last S record the file may hold normals, which measure.py never reads:
//   N <index of the S record, from 0> <npts>
//   nx ny nz                                             npts rows
//
// Keys:
//   quads=N         target quad count; the core gets 2 N triangles (default 2000)
//   scaling=X       quad edge relative to the working edge (default 1)
//   solves=a,b,c    solve once per value, in this order, on the same session; the last result is written
//   rebuild=1       build the working mesh twice before solving (the second build must give the same mesh)
//   adapt=X aniso=X sharp=DEG smooth=DEG                 working and solve parameters (0.5, 0, 90, 0)
//   strength=X      guide strength, 0..1 (default 0.8); 0 switches Flow and Loop off
//   radius=X        replaces the radius of every flow and loop stroke, in mesh units
//   radius_edges=X  the same, in nominal quad edges sqrt(area / quads)
//   weight=X        replaces the strength of every flow and loop stroke
//   multiplier=X    replaces the size multiplier of every density stroke
//   keep=0|1        keep real openings (default 1)
//   cut=nx,ny,nz,d  loops on this plane are never filled
//   threads=N       0 = all cores (default)
#include <chrono>
#include <retopro/core_api.h>

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <fstream>
#include <iostream>
#include <map>
#include <sstream>
#include <string>
#include <vector>

using retopro::Faces;
using retopro::Vec3;

static bool readObj(const char* path, std::vector<Vec3>* vertices, Faces* faces)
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

static bool writeObj(const std::string& path, const std::vector<Vec3>& vertices, const Faces& faces)
{
    FILE* file = std::fopen(path.c_str(), "wb");
    if (nullptr == file)
        return false;
    for (const auto& v : vertices)
        std::fprintf(file, "v %.9g %.9g %.9g\n", v.x(), v.y(), v.z());
    for (const auto& face : faces) {
        std::fputc('f', file);
        for (size_t index : face)
            std::fprintf(file, " %zu", index + 1);
        std::fputc('\n', file);
    }
    return 0 == std::fclose(file);
}

static bool readStrokes(const char* path, std::vector<retopro::CoreStroke>* strokes)
{
    std::ifstream in(path);
    if (!in)
        return false;
    std::string tag;
    while (in >> tag) {
        if (tag == "S") {
            std::string kind;
            double weight = 1.0, radius = 0.0;
            int closed = 0;
            size_t count = 0;
            if (!(in >> kind >> weight >> radius >> closed >> count))
                return false;
            retopro::CoreStroke stroke;
            if (kind == "flow") {
                stroke.kind = retopro::StrokeKind::Flow;
            } else if (kind == "loop") {
                stroke.kind = retopro::StrokeKind::Loop;
            } else if (kind == "density") {
                stroke.kind = retopro::StrokeKind::Density;
            } else {
                return false;
            }
            stroke.closed = 0 != closed;
            stroke.radius = radius;
            if (retopro::StrokeKind::Density == stroke.kind)
                stroke.sizeMultiplier = weight;
            else
                stroke.strength = weight < 0.0 ? 0.0 : weight > 1.0 ? 1.0 : weight;
            for (size_t i = 0; i < count; ++i) {
                double x, y, z;
                if (!(in >> x >> y >> z))
                    return false;
                stroke.points.push_back(Vec3(x, y, z));
            }
            strokes->push_back(stroke);
        } else if (tag == "N") {
            size_t index = 0, count = 0;
            if (!(in >> index >> count) || index >= strokes->size() || count != (*strokes)[index].points.size())
                return false;
            auto& normals = (*strokes)[index].normals;
            normals.clear();
            for (size_t i = 0; i < count; ++i) {
                double x, y, z;
                if (!(in >> x >> y >> z))
                    return false;
                normals.push_back(Vec3(x, y, z));
            }
        } else {
            return false;
        }
    }
    return true;
}

static double meshArea(const std::vector<Vec3>& vertices, const Faces& triangles)
{
    double area = 0.0;
    for (const auto& t : triangles)
        area += Vec3::area(vertices[t[0]], vertices[t[1]], vertices[t[2]]);
    return area;
}

// Interior vertices whose edge count is not 4: what the study's scripts read as "singular".
static size_t irregularVertices(size_t vertexCount, const Faces& faces)
{
    std::map<std::pair<size_t, size_t>, int> edges;
    for (const auto& face : faces)
        for (size_t i = 0; i < face.size(); ++i) {
            const size_t a = face[i], b = face[(i + 1) % face.size()];
            ++edges[{ a < b ? a : b, a < b ? b : a }];
        }
    std::vector<int> valence(vertexCount, 0);
    std::vector<char> border(vertexCount, 0);
    for (const auto& edge : edges) {
        ++valence[edge.first.first];
        ++valence[edge.first.second];
        if (1 == edge.second)
            border[edge.first.first] = border[edge.first.second] = 1;
    }
    size_t count = 0;
    for (size_t v = 0; v < vertexCount; ++v)
        if (!border[v] && 0 != valence[v] && 4 != valence[v])
            ++count;
    return count;
}

int main(int argc, char** argv)
{
#ifdef __APPLE__
    setenv("VECLIB_MAXIMUM_THREADS", "1", 1);
#endif
    if (argc < 4) {
        std::cerr << "usage: core_driver in.obj strokes|- <out> [key=value ...]\n";
        return 2;
    }
    std::vector<Vec3> vertices;
    Faces triangles;
    if (!readObj(argv[1], &vertices, &triangles)) {
        std::cerr << "cannot read " << argv[1] << "\n";
        return 3;
    }
    std::vector<retopro::CoreStroke> strokes;
    if (0 != std::strcmp(argv[2], "-") && !readStrokes(argv[2], &strokes)) {
        std::cerr << "cannot read " << argv[2] << "\n";
        return 3;
    }

    double quads = 2000.0, radius = -1.0, radiusEdges = -1.0, weight = -1.0, multiplier = -1.0;
    size_t threads = 0;
    bool rebuild = false;
    std::vector<double> scalings;
    retopro::WorkingParams working;
    retopro::SolveParams solve;
    for (int i = 4; i < argc; ++i) {
        const std::string argument = argv[i];
        const size_t equals = argument.find('=');
        if (std::string::npos == equals) {
            std::cerr << "bad argument " << argument << "\n";
            return 2;
        }
        const std::string key = argument.substr(0, equals);
        const char* text = argument.c_str() + equals + 1;
        const double value = std::atof(text);
        if (key == "quads") {
            quads = value;
        } else if (key == "scaling") {
            scalings.assign(1, value);
        } else if (key == "solves") {
            scalings.clear();
            std::istringstream list(text);
            std::string item;
            while (std::getline(list, item, ','))
                scalings.push_back(std::atof(item.c_str()));
        } else if (key == "rebuild") {
            rebuild = 0.0 != value;
        } else if (key == "adapt") {
            working.adaptivity = value;
        } else if (key == "aniso") {
            solve.anisotropy = value;
        } else if (key == "sharp") {
            working.sharpDegrees = value;
        } else if (key == "smooth") {
            working.smoothNormalDegrees = value;
        } else if (key == "strength") {
            solve.guideStrength = value;
        } else if (key == "radius") {
            radius = value;
        } else if (key == "radius_edges") {
            radiusEdges = value;
        } else if (key == "weight") {
            weight = value;
        } else if (key == "multiplier") {
            multiplier = value;
        } else if (key == "keep") {
            solve.keepOpenings = 0.0 != value;
        } else if (key == "cut") {
            if (4 != std::sscanf(text, "%lf,%lf,%lf,%lf", &solve.cutPlane[0], &solve.cutPlane[1], &solve.cutPlane[2], &solve.cutPlane[3])) {
                std::cerr << "cut needs nx,ny,nz,d\n";
                return 2;
            }
            solve.hasCutPlane = true;
        } else if (key == "threads") {
            threads = (size_t)value;
        } else {
            std::cerr << "bad key " << key << "\n";
            return 2;
        }
    }
    if (quads < 1.0) {
        std::cerr << "quads must be at least 1\n";
        return 2;
    }
    if (scalings.empty())
        scalings.push_back(1.0);

    const double nominalEdge = std::sqrt(meshArea(vertices, triangles) / quads);
    for (auto& stroke : strokes) {
        if (retopro::StrokeKind::Density == stroke.kind) {
            if (multiplier > 0.0)
                stroke.sizeMultiplier = multiplier;
            continue;
        }
        if (radiusEdges > 0.0)
            stroke.radius = radiusEdges * nominalEdge;
        if (radius > 0.0)
            stroke.radius = radius;
        if (weight >= 0.0)
            stroke.strength = weight > 1.0 ? 1.0 : weight;
    }

    try {
        if (threads > 0)
            retopro::CoreSession::setThreadCount(threads);
        retopro::CoreSession session(std::move(vertices), std::move(triangles), std::move(strokes));
        working.targetTriangles = (size_t)(2.0 * quads);
        const auto buildStart = std::chrono::steady_clock::now();
        session.buildWorkingMesh(working);
        const auto buildEnd = std::chrono::steady_clock::now();
        if (rebuild)
            session.buildWorkingMesh(working);
        std::vector<Vec3> isoVertices;
        Faces isoTriangles;
        session.workingMesh(&isoVertices, &isoTriangles);
        const double workingEdge = session.workingEdgeLength();
        const size_t workingTriangles = session.workingTriangleCount();
        retopro::SolveResult result;
        const auto solveStart = std::chrono::steady_clock::now();
        for (double scaling : scalings) {
            solve.scaling = scaling;
            session.solve(solve, &result);
        }
        const auto solveEnd = std::chrono::steady_clock::now();
        const std::string out = argv[3];
        if (!writeObj(out + "_quad.obj", result.vertices, result.faces) || !writeObj(out + "_iso.obj", isoVertices, isoTriangles)) {
            std::cerr << "cannot write " << out << "_*.obj\n";
            return 4;
        }
        size_t quadCount = 0;
        for (const auto& face : result.faces)
            quadCount += 4 == face.size();
        std::printf("ok=%d iso_tris=%zu faces=%zu quads=%zu working_edge=%.9g capabilities=%u singular=%zu\n",
            result.faces.empty() ? 0 : 1, workingTriangles, result.faces.size(), quadCount, workingEdge,
            retopro::CoreSession::capabilities(), irregularVertices(result.vertices.size(), result.faces));
        for (size_t i = 0; i < result.islands.size(); ++i) {
            const auto& island = result.islands[i];
            std::printf("island %zu: input_triangles=%zu working_triangles=%zu output_faces=%zu input_area=%.9g failed=%d %s\n",
                i, island.inputTriangles, island.workingTriangles, island.outputFaces, island.inputArea,
                island.failed ? 1 : 0, island.message.c_str());
        }
        // The working mesh once and all solves together, without reading and writing the files.
        std::printf("times: build_ms=%.1f solve_ms=%.1f solves=%zu\n",
            std::chrono::duration<double, std::milli>(buildEnd - buildStart).count(),
            std::chrono::duration<double, std::milli>(solveEnd - solveStart).count(), scalings.size());
        return result.faces.empty() ? 1 : 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << "\n";
        return 6;
    }
}

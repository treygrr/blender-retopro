// SPDX-License-Identifier: MIT
#include "pipeline.h"
#include "clean.h"
#include "fit.h"
#include "json_writer.h"
#include "measure.h"
#include "platform.h"
#include "rpguides.h"
#include "rpmesh.h"
#include "strokes.h"
#include "symmetry.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <exception>
#include <retopro/core_api.h>
#include <unordered_set>

namespace {

using Clock = std::chrono::steady_clock;

constexpr double kAutomaticRadius = 5.0; // quad edges; the same number as the addon's default influence
// The largest radius of a stroke that a core is given, in its units (the model spans -1..1). Beyond the model a
// radius makes no difference to it, and a core need not cope with 3e38: the hard-surface core took a stroke with
// points and radius at 3e38 for one that lies within its own radius of the surface, and crashed or did not end.
constexpr double kCoreRadiusLimit = 1000.0;
constexpr double kCountWarning = 0.15; // count_off_target
constexpr double kCoverageWarning = 0.97, kPatchWarning = 0.01; // low_coverage
constexpr double kAsymmetryWarning = 0.01; // asymmetric_source
constexpr size_t kListLimit = 20; // lost islands and lost patches in the report

// --- result geometry ---------------------------------------------------------------------------------------------------

// Removes vertices that no face uses and keeps the order of the others.
void compact(Mesh* mesh)
{
    const size_t unused = (size_t)-1;
    std::vector<size_t> newIndex(mesh->vertices.size(), unused);
    for (const auto& face : mesh->faces) {
        for (size_t index : face)
            newIndex[index] = 0;
    }
    size_t count = 0;
    for (size_t i = 0; i < newIndex.size(); ++i) {
        if (unused == newIndex[i])
            continue;
        mesh->vertices[count] = mesh->vertices[i];
        newIndex[i] = count++;
    }
    mesh->vertices.resize(count);
    for (auto& face : mesh->faces) {
        for (size_t& index : face)
            index = newIndex[index];
    }
}

// Splits every polygon with more than four corners into quads and at most one triangle, as a fan. The fan starts at the
// corner whose diagonals repeat the fewest existing edges, because such an edge would get more than two faces, and then
// at the one with the shortest diagonals. Returns how many polygons were split.
size_t splitPolygons(Mesh* mesh)
{
    const auto edgeKey = [](size_t a, size_t b) { return (uint64_t)std::min(a, b) << 32 | (uint64_t)std::max(a, b); };
    std::unordered_set<uint64_t> edges; // only asked for membership, so its order does not matter
    if (std::any_of(mesh->faces.begin(), mesh->faces.end(), [](const std::vector<size_t>& face) { return face.size() > 4; })) {
        for (const auto& face : mesh->faces) {
            for (size_t i = 0; i < face.size(); ++i)
                edges.insert(edgeKey(face[i], face[(i + 1) % face.size()]));
        }
    }
    retopro::Faces faces;
    faces.reserve(mesh->faces.size());
    size_t splits = 0;
    for (auto& polygon : mesh->faces) {
        // A corner that repeats its neighbour would give an edge without length.
        polygon.erase(std::unique(polygon.begin(), polygon.end()), polygon.end());
        while (polygon.size() > 1 && polygon.front() == polygon.back())
            polygon.pop_back();
        const size_t n = polygon.size();
        if (n < 3)
            continue;
        if (n <= 4) {
            faces.push_back(polygon);
            continue;
        }
        size_t best = 0;
        std::pair<size_t, double> bestCost(n, 0.0); // repeated edges, total length
        for (size_t start = 0; start < n; ++start) {
            std::pair<size_t, double> cost(0, 0.0);
            for (size_t k = 3; k + 1 < n; k += 2) {
                const size_t a = polygon[start], b = polygon[(start + k) % n];
                cost.first += edges.count(edgeKey(a, b));
                cost.second += distance(mesh->vertices[a], mesh->vertices[b]);
            }
            if (cost < bestCost) {
                best = start;
                bestCost = cost;
            }
        }
        std::rotate(polygon.begin(), polygon.begin() + (std::ptrdiff_t)best, polygon.end());
        for (size_t k = 3; k + 1 < n; k += 2)
            edges.insert(edgeKey(polygon[0], polygon[k]));
        size_t k = 1;
        for (; k + 2 < n; k += 2)
            faces.push_back({ polygon[0], polygon[k], polygon[k + 1], polygon[k + 2] });
        if (k + 1 < n)
            faces.push_back({ polygon[0], polygon[k], polygon[k + 1] });
        ++splits;
    }
    mesh->faces.swap(faces);
    return splits;
}

// q = (p - centre) / scale puts the longest side of the bounding box at 2 (ENGINE_CONTRACT section 3). The core
// rounds positions to an absolute grid, so it must never see the model in its own size.
struct Normalisation {
    Vec3 centre;
    double scale = 1.0;

    explicit Normalisation(const std::vector<Vec3>& points)
    {
        Box box;
        for (const Vec3& p : points)
            box.add(p);
        const Vec3 size = box.size();
        centre = box.centre();
        scale = 0.5 * std::max({ size.x(), size.y(), size.z() });
        if (!(scale > 0.0))
            scale = 1.0;
    }
    Vec3 apply(const Vec3& p) const { return (p - centre) / scale; }
    // The file holds float32, so the result is rounded here already: everything measured is what will be written.
    Vec3 undo(const Vec3& q) const
    {
        const Vec3 p = q * scale + centre;
        return Vec3((double)(float)p.x(), (double)(float)p.y(), (double)(float)p.z());
    }
};

void writeObj(const std::string& path, const std::vector<Vec3>& vertices, const retopro::Faces& faces)
{
    std::string text;
    char line[96];
    for (const auto& v : vertices) {
        std::snprintf(line, sizeof line, "v %.9g %.9g %.9g\n", v.x(), v.y(), v.z());
        text += line;
    }
    for (const auto& face : faces) {
        text += 'f';
        for (size_t index : face)
            text += " " + std::to_string(index + 1);
        text += '\n';
    }
    writeFile(path, std::vector<unsigned char>(text.begin(), text.end()));
}

// --- strokes -----------------------------------------------------------------------------------------------------------

// What happens to one record of the guides file in one attempt.
struct StrokePlan {
    enum Fate {
        Measured, // compared with the result; `followed`, `partly` or `not_followed`
        Unsupported, // a seam, or a kind that the linked core cannot follow
        Disabled, // strength 0
        OtherSide, // dropped by the symmetry cut
        TooShort // crosses the plane, but nothing long enough is left on the kept side
    };
    Fate fate = Measured;
    bool toCore = false;
    std::vector<StrokePiece> pieces; // world units; the part on the kept side when the mesh is cut
};

double worldRadius(const GuideRecord& record, double edge)
{
    if (0.0 == record.radius)
        return kAutomaticRadius * edge;
    return record.radiusInEdges ? record.radius * edge : record.radius;
}

StrokePiece wholeStroke(const GuideRecord& record)
{
    StrokePiece piece;
    piece.points = record.points;
    piece.normals = record.normals;
    piece.closed = record.closed;
    return piece;
}

bool coreFollows(StrokeType type)
{
    const unsigned core = retopro::CoreSession::capabilities();
    return 0 != (core & (StrokeFlow == type ? retopro::CapFlow : StrokeLoop == type ? retopro::CapLoop : retopro::CapDensity));
}

// `cut` is the symmetry plane when the mesh is cut there, else null.
std::vector<StrokePlan> planStrokes(const std::vector<GuideRecord>& records, const Options& options, const Plane* cut, double edge, bool measureOnly)
{
    std::vector<StrokePlan> plans(records.size());
    for (size_t i = 0; i < records.size(); ++i) {
        const GuideRecord& record = records[i];
        StrokePlan& plan = plans[i];
        if (StrokeSeam == record.type) {
            plan.fate = StrokePlan::Unsupported;
            continue;
        }
        symmetry::StrokeSide side = symmetry::StrokeSide::Kept;
        if (nullptr != cut)
            side = symmetry::cutStroke(record, *cut, edge, &plan.pieces);
        else
            plan.pieces.push_back(wholeStroke(record));
        // A given mesh is measured against every stroke, whatever this build could have followed.
        const bool supported = measureOnly || coreFollows(record.type);
        const bool disabled = 0.0 == record.strength || (StrokeDensity != record.type && 0.0 == options.guideStrength);
        // Where several reasons apply, the first in the order of ENGINE_CONTRACT section 7.3 is reported.
        if (symmetry::StrokeSide::TooShort == side)
            plan.fate = StrokePlan::TooShort;
        else if (!supported)
            plan.fate = StrokePlan::Unsupported;
        else if (disabled)
            plan.fate = StrokePlan::Disabled;
        else if (symmetry::StrokeSide::OtherSide == side)
            plan.fate = StrokePlan::OtherSide;
        // A centre line is not given to the core: the cut itself is an edge loop there. Paint that changes nothing
        // is left out as well.
        plan.toCore = StrokePlan::Measured == plan.fate && !measureOnly && symmetry::StrokeSide::CentreLine != side
            && !(StrokeDensity == record.type && 1.0 == record.sizeMultiplier);
    }
    return plans;
}

std::vector<retopro::CoreStroke> coreStrokes(const std::vector<GuideRecord>& records, const std::vector<StrokePlan>& plans, const Normalisation& normalisation, double edge)
{
    std::vector<retopro::CoreStroke> out;
    for (size_t i = 0; i < records.size(); ++i) {
        if (!plans[i].toCore)
            continue;
        for (const StrokePiece& piece : plans[i].pieces) {
            retopro::CoreStroke stroke;
            stroke.kind = StrokeFlow == records[i].type ? retopro::StrokeKind::Flow : StrokeLoop == records[i].type ? retopro::StrokeKind::Loop : retopro::StrokeKind::Density;
            stroke.closed = piece.closed;
            stroke.strength = records[i].strength;
            stroke.radius = std::min(worldRadius(records[i], edge) / normalisation.scale, kCoreRadiusLimit);
            stroke.sizeMultiplier = records[i].sizeMultiplier;
            stroke.points.reserve(piece.points.size());
            for (const Vec3& p : piece.points)
                stroke.points.push_back(normalisation.apply(p));
            stroke.normals = piece.normals;
            out.push_back(std::move(stroke));
        }
    }
    return out;
}

struct StrokeVerdict {
    const char* status = "ignored";
    const char* reason = "";
};

StrokeVerdict judgeStroke(const GuideRecord& record, const StrokePlan& plan, const StrokeMetrics& metrics)
{
    switch (plan.fate) {
    case StrokePlan::Unsupported:
        return { "ignored", "unsupported" };
    case StrokePlan::Disabled:
        return { "ignored", "disabled" };
    case StrokePlan::OtherSide:
        return { "ignored", "other_side" };
    case StrokePlan::TooShort:
        return { "ignored", "too_few_quads" };
    case StrokePlan::Measured:
        break;
    }
    int grade = 0; // 2 followed, 1 partly, 0 not followed
    const double m = record.sizeMultiplier;
    if (StrokeFlow == record.type)
        grade = !metrics.hasFlowError ? 0 : metrics.flowError <= 15.0 ? 2 : metrics.flowError <= 20.0 ? 1 : 0;
    else if (StrokeLoop == record.type)
        grade = !metrics.hasLoopCoverage ? 0 : metrics.loopCoverage >= 0.85 ? 2 : metrics.loopCoverage >= 0.60 ? 1 : 0;
    else if (1.0 == m)
        grade = 2; // nothing was asked for
    else if (!metrics.hasSize)
        grade = 0;
    else if (m < 1.0)
        grade = metrics.sizeAchieved <= 1.35 * m ? 2 : metrics.sizeAchieved <= 1.7 * m ? 1 : 0;
    else
        grade = metrics.sizeAchieved >= 0.75 * m ? 2 : metrics.sizeAchieved >= 0.6 * m ? 1 : 0;
    if (2 == grade)
        return { "followed", "" };
    return { 1 == grade ? "partly" : "not_followed",
        metrics.tooFewQuads ? "too_few_quads" : metrics.conflict ? "conflict" : metrics.offSurface ? "off_surface" : "unknown" };
}

// --- remeshing ---------------------------------------------------------------------------------------------------------

// Progress bands of ENGINE_CONTRACT section 6.3, over all solves of the run.
struct Bands {
    size_t solves = 0;
    double low() const { return 0 == solves ? 0.25 : 0.95 - 0.35 * std::pow(0.5, (double)(solves - 1)); }
    double high() const { return 0.95 - 0.35 * std::pow(0.5, (double)solves); }
};

// One remeshed result with what was measured on it.
struct Candidate {
    Mesh mesh; // final: split, mirrored, world units
    Topology topology;
    Coverage coverage;
    size_t splitNgons = 0;
    size_t sharpEdgesDropped = 0; // islands that the core solved without their sharp edges
    Mesh working, raw; // only with --dump-dir
};

struct Remesh {
    const Options* options = nullptr;
    const CleanedMesh* cleaned = nullptr;
    const std::vector<SurfaceSample>* samples = nullptr;
    const Normalisation* normalisation = nullptr;
    Bands* bands = nullptr;
    std::vector<FitSolve>* solves = nullptr; // of the whole run, for the report
};

// What mirroring needs, when the mesh is half of the source.
struct Mirror {
    Plane plane;
    const symmetry::HalfMesh* half = nullptr;
    const std::vector<Vec3>* openings = nullptr;
};

// For developers (ARCHITECTURE 10.5, not part of the contract): with the environment variable
// RETOPRO_ENGINE_DUMP_SOLVES=<existing folder> the mesh of every fit solve is written there as solve-<n>.rpmesh, n
// counting the solves of the run from 1. It is the mesh that the fit judges, in world units and with its polygons
// split; with symmetry the half before it is mirrored and joined. A file that cannot be written is said on stderr
// and changes nothing else.
void dumpSolve(const Mesh& mesh, size_t number)
{
    const char* folder = std::getenv("RETOPRO_ENGINE_DUMP_SOLVES");
    if (nullptr == folder || 0 == *folder)
        return;
    const std::string path = std::string(folder) + "/solve-" + std::to_string(number) + ".rpmesh";
    try {
        writeFile(path, serialiseMesh(mesh));
    } catch (const std::exception& error) {
        std::fprintf(stderr, "retopro-engine: RETOPRO_ENGINE_DUMP_SOLVES: cannot write %s (%s)\n", path.c_str(), error.what());
    } catch (...) {
        std::fprintf(stderr, "retopro-engine: RETOPRO_ENGINE_DUMP_SOLVES: cannot write %s\n", path.c_str());
    }
}

// Fits the count on `mesh` (world units) with at most `iterations` solves and leaves the best result in *best.
// False when no solve was usable.
bool remesh(const Remesh& run, const TriMesh& mesh, std::vector<retopro::CoreStroke> strokes, const Mirror* mirror, size_t iterations, Candidate* best)
{
    const Options& options = *run.options;
    const Normalisation& normalisation = *run.normalisation;
    std::vector<Vec3> vertices(mesh.vertices.size());
    for (size_t i = 0; i < vertices.size(); ++i)
        vertices[i] = normalisation.apply(mesh.vertices[i]);
    retopro::Faces triangles(mesh.triangles.size());
    for (size_t i = 0; i < triangles.size(); ++i)
        triangles[i] = { mesh.triangles[i][0], mesh.triangles[i][1], mesh.triangles[i][2] };
    retopro::CoreSession session(std::move(vertices), std::move(triangles), std::move(strokes));

    double low = 0.05, high = 0.25;
    session.setProgress([&](double fraction, const char* message) {
        events::progress(low + (high - low) * fraction, nullptr != message && 0 != *message ? message : "Remeshing");
    });

    retopro::WorkingParams working;
    working.adaptivity = options.adaptivity;
    working.sharpDegrees = options.sharpAngle;
    retopro::SolveParams solve;
    solve.anisotropy = options.anisotropy;
    solve.guideStrength = options.guideStrength;
    solve.keepOpenings = options.keepOpenings;
    if (nullptr != mirror) {
        // n.p = d in world units is n.q = (d - n.c) / k for the core.
        solve.hasCutPlane = true;
        const Vec3& n = mirror->plane.normal;
        solve.cutPlane[0] = n.x();
        solve.cutPlane[1] = n.y();
        solve.cutPlane[2] = n.z();
        solve.cutPlane[3] = (mirror->plane.offset - dot(n, normalisation.centre)) / normalisation.scale;
    }

    bool buildWanted = false;
    Candidate latest;
    FitCallbacks callbacks;
    callbacks.rebuild = [&](size_t triangleTarget) {
        working.targetTriangles = triangleTarget;
        buildWanted = true;
    };
    callbacks.solve = [&](double scaling) {
        // A new working mesh belongs to the solve that needs it. Only the very first one has a band of its own.
        const double bandLow = run.bands->low(), bandHigh = run.bands->high();
        const bool first = 0 == run.bands->solves;
        ++run.bands->solves;
        if (buildWanted) {
            low = first ? 0.05 : bandLow;
            high = first ? 0.25 : bandLow + 0.3 * (bandHigh - bandLow);
            events::progress(low, "Building working mesh");
            session.buildWorkingMesh(working);
            buildWanted = false;
            low = first ? bandLow : high;
        } else {
            low = bandLow;
        }
        high = bandHigh;
        events::progress(low, "Remeshing");
        solve.scaling = scaling;
        retopro::SolveResult solved;
        session.solve(solve, &solved);
        events::progress(high, "Checking result");

        latest = Candidate();
        FitEvaluation evaluation;
        evaluation.workingTriangles = session.workingTriangleCount();
        for (const retopro::IslandInfo& island : solved.islands)
            latest.sharpEdgesDropped += island.sharpEdgesDropped ? 1 : 0;
        Mesh result;
        result.vertices.resize(solved.vertices.size());
        for (size_t i = 0; i < result.vertices.size(); ++i) {
            const Vec3& q = solved.vertices[i];
            if (!std::isfinite(q.x()) || !std::isfinite(q.y()) || !std::isfinite(q.z()))
                throw EngineError(ExitInternal, "internal", "The result has invalid coordinates");
            result.vertices[i] = normalisation.undo(q);
        }
        for (const auto& face : solved.faces) {
            for (size_t index : face) {
                if (index >= result.vertices.size())
                    throw EngineError(ExitInternal, "internal", "The result refers to vertices that do not exist");
            }
        }
        result.faces = std::move(solved.faces);
        if (!options.dumpDir.empty()) {
            latest.raw = result;
            session.workingMesh(&latest.working.vertices, &latest.working.faces);
            for (Vec3& q : latest.working.vertices)
                q = normalisation.undo(q);
        }
        latest.splitNgons = splitPolygons(&result);
        compact(&result);
        dumpSolve(result, run.bands->solves);
        if (result.faces.empty())
            return evaluation;
        if (nullptr != mirror) {
            symmetry::JoinInput join;
            join.half = &result;
            join.plane = mirror->plane;
            join.workingEdge = session.workingEdgeLength() * normalisation.scale;
            join.cutLoops = &mirror->half->cutLoops;
            join.openings = mirror->openings;
            symmetry::JoinResult joined = symmetry::mirrorAndJoin(join);
            if (!joined.accepted) {
                std::fprintf(stderr, "retopro-engine: symmetry: %s\n", joined.reason.c_str());
                evaluation.faces = 2 * result.faces.size();
                evaluation.usable = false;
                // A hole at the cut comes and goes with the scaling, so the fit may solve the half once more
                // before the whole mesh is solved without symmetry.
                evaluation.worthAnother = true;
                return evaluation;
            }
            latest.splitNgons *= 2;
            result = std::move(joined.mesh);
            compact(&result); // a face that lay in the plane may have left vertices behind
        }
        latest.topology = measureTopology(result);
        latest.coverage = measureCoverage(*run.samples, CoverageProbe(result, latest.topology.medianEdge, *run.cleaned));
        latest.mesh = std::move(result);
        evaluation.faces = latest.mesh.faces.size();
        evaluation.coverage = latest.coverage.ratio;
        // What another scaling may not have: holes that the source does not have (on thin parts they come and go
        // with the scaling), and islands that lost their sharp edges. The fit prefers a solve without them.
        evaluation.flaws = latest.sharpEdgesDropped;
        if (latest.topology.boundaryEdges > 0) {
            const size_t holes = countNewOpenings(*run.cleaned, latest.mesh, latest.topology.medianEdge);
            evaluation.flaws += holes;
            evaluation.flawSize = holes > 0 ? latest.topology.boundaryEdges : 0;
            evaluation.flawsMayPass = holes > 0;
        }
        // A mirrored half that does not cover the source is given up at once (ENGINE_CONTRACT section 11, step 6):
        // what is missing is the other side, and no finer working mesh brings that back.
        if (nullptr != mirror && evaluation.coverage < options.minCoverage) {
            std::fprintf(stderr, "retopro-engine: symmetry: the mirrored half covers %.3f of the source\n", evaluation.coverage);
            evaluation.usable = false;
        }
        return evaluation;
    };
    callbacks.keep = [&]() { *best = std::move(latest); };

    FitSettings settings;
    settings.target = options.targetQuads;
    settings.triangleTarget = nullptr != mirror ? options.targetQuads : 2 * options.targetQuads;
    settings.tolerance = options.fitTolerance;
    settings.iterations = iterations;
    settings.minCoverage = options.minCoverage;
    settings.countLimit = kCountWarning;
    settings.stopWhenUnusable = nullptr != mirror;
    const FitOutcome outcome = fitCount(settings, callbacks);
    run.solves->insert(run.solves->end(), outcome.solves.begin(), outcome.solves.end());
    return outcome.found;
}

std::string point(const Vec3& p)
{
    return json::vector3(p.x(), p.y(), p.z());
}

}

ExitCode runPipeline(const Options& options, Clock::time_point started)
{
    retopro::CoreSession::setThreadCount(options.threads);
    const bool measureOnly = !options.measureOnly.empty();
    const unsigned core = retopro::CoreSession::capabilities();

    // --- read ----------------------------------------------------------------------------------------------------------
    events::progress(0.0, "Reading mesh");
    TriMesh source = parseTriangles(readFile(options.input));
    std::vector<GuideRecord> records;
    if (!options.guides.empty())
        records = parseGuides(readFile(options.guides));
    Candidate chosen;
    if (measureOnly)
        chosen.mesh = parsePolygons(readFile(options.measureOnly));

    // --- clean ---------------------------------------------------------------------------------------------------------
    events::progress(0.02, "Cleaning mesh");
    const CleanedMesh cleaned = cleanMesh(source, options.targetQuads);
    source = TriMesh();
    const double edge = std::sqrt(cleaned.area / (double)options.targetQuads); // nominal quad edge, world units
    if (cleaned.nonmanifoldEdges > 0)
        events::warning("nonmanifold_input", std::to_string(cleaned.nonmanifoldEdges) + " edges have more than two faces");
    if (cleaned.skippedIslands > 0)
        events::warning("islands_skipped", std::to_string(cleaned.skippedIslands) + (1 == cleaned.skippedIslands ? " small loose part was left out" : " small loose parts were left out"));

    // Openings of what is remeshed. Debris has rims, too, but nothing can close or open them.
    size_t openEdges = 0;
    for (const Island& island : cleaned.islands)
        openEdges += island.skipped ? 0 : island.boundaryEdges;

    const auto isSeam = [](const GuideRecord& record) { return StrokeSeam == record.type; };
    if (std::any_of(records.begin(), records.end(), isSeam))
        events::warning("seam_ignored", "Seam strokes are not used by the engine");
    if (!measureOnly) {
        if (std::any_of(records.begin(), records.end(), [&](const GuideRecord& record) { return !isSeam(record) && !coreFollows(record.type); }))
            events::warning("guides_unsupported", "This engine cannot follow some of the guide strokes");
        if (options.keepOpenings && openEdges > 0 && 0 == (core & retopro::CapKeepOpenings))
            events::warning("keep_openings_unsupported", "This engine may close openings of the mesh");
        if (options.symmetry && 0 == (core & retopro::CapCutPlane))
            events::warning("symmetry_unsupported", "This engine cannot keep the symmetry cut open");
    }

    events::progress(0.04, "Preparing");
    const std::vector<SurfaceSample> samples = sampleSurface(cleaned);
    InputSurface input(cleaned);
    Plane plane;
    plane.normal = Vec3(options.symmetryPlane[0], options.symmetryPlane[1], options.symmetryPlane[2]);
    plane.offset = options.symmetryPlane[3];

    // --- remesh --------------------------------------------------------------------------------------------------------
    std::vector<FitSolve> solves;
    std::vector<StrokePlan> plans;
    bool symmetric = false; // strokes are measured on the kept side only
    if (measureOnly) {
        if (chosen.mesh.faces.empty())
            throw EngineError(ExitEmptyResult, "empty_result", "The mesh to measure has no faces");
        chosen.splitNgons = splitPolygons(&chosen.mesh);
        chosen.topology = measureTopology(chosen.mesh);
        chosen.coverage = measureCoverage(samples, CoverageProbe(chosen.mesh, chosen.topology.medianEdge, cleaned));
        symmetric = options.symmetry;
        plans = planStrokes(records, options, symmetric ? &plane : nullptr, edge, true);
    } else {
        const TriMesh kept = keptMesh(cleaned);
        const Normalisation normalisation(kept.vertices);
        Bands bands;
        Remesh run;
        run.options = &options;
        run.cleaned = &cleaned;
        run.samples = &samples;
        run.normalisation = &normalisation;
        run.bands = &bands;
        run.solves = &solves;
        // --fit-iterations is the number of solves of the whole job. A fallback gets what symmetry left of it, and
        // one solve in any case.
        const size_t budget = options.targetQuads > kLargeTarget ? std::min<size_t>(options.fitIterations, 2) : options.fitIterations;
        bool found = false;
        if (options.symmetry) {
            const double snap = 1e-6 * cleaned.keptDiagonal;
            const symmetry::HalfMesh half = symmetry::cutMesh(kept, plane, snap);
            // Far enough for every working mesh that the fit may build.
            const std::vector<Vec3> openings = symmetry::openingsAtPlane(cleaned, plane, 8.0 * edge, snap);
            // A mesh that lies wholly on the kept side and has no edge in the plane is not cut by it. Its mirror image
            // would be a second, separate copy: surface that the source does not have. So nothing is mirrored then
            // (ENGINE_CONTRACT section 11, step 6). A half model whose open rim lies in the plane is joined as usual.
            bool divided = !half.cutLoops.empty();
            for (size_t v = 0; !divided && v < kept.vertices.size(); ++v)
                divided = plane.side(kept.vertices[v]) < -snap;
            if (divided && !half.mesh.triangles.empty()) {
                Mirror mirror;
                mirror.plane = plane;
                mirror.half = &half;
                mirror.openings = &openings;
                plans = planStrokes(records, options, &plane, edge, false);
                found = remesh(run, half.mesh, coreStrokes(records, plans, normalisation, edge), &mirror, budget, &chosen);
            }
            // The fallback of ENGINE_CONTRACT section 11: the join or the coverage failed.
            symmetric = found;
            if (!symmetric) {
                events::warning("symmetry_failed", "Symmetry did not work here; the result is not mirrored");
            } else if (!options.keepOpenings && symmetry::openingCrossesPlane(cleaned, plane, snap)) {
                events::warning("opening_on_symmetry_plane", "An opening on the symmetry plane stays open");
            }
        }
        if (!found) {
            plans = planStrokes(records, options, nullptr, edge, false);
            const size_t left = budget > solves.size() ? budget - solves.size() : 1;
            found = remesh(run, kept, coreStrokes(records, plans, normalisation, edge), nullptr, left, &chosen);
        }
        if (!found)
            throw EngineError(ExitEmptyResult, "empty_result", "The remesher produced no faces");
        if (!options.dumpDir.empty()) {
            writeObj(options.dumpDir + "/working.obj", chosen.working.vertices, chosen.working.faces);
            writeObj(options.dumpDir + "/raw.obj", chosen.raw.vertices, chosen.raw.faces);
        }
    }

    // --- measure -------------------------------------------------------------------------------------------------------
    events::progress(0.95, "Measuring result");
    const Mesh& result = chosen.mesh;
    const Topology& output = chosen.topology;
    const size_t faces = result.faces.size();
    const size_t quads = (size_t)std::count_if(result.faces.begin(), result.faces.end(), [](const std::vector<size_t>& face) { return 4 == face.size(); });
    const double error = (double)faces / (double)options.targetQuads - 1.0;
    const double ratio = chosen.coverage.ratio;

    const std::vector<LostPatch> lostPatches = findLostPatches(samples, chosen.coverage.covered, cleaned.area);
    const std::vector<LostIsland> lostIslands = findLostIslands(cleaned, samples, result, output.medianEdge, &input);

    std::vector<StrokeInput> strokeInputs(records.size());
    for (size_t i = 0; i < records.size(); ++i) {
        StrokeInput& stroke = strokeInputs[i];
        stroke.type = records[i].type;
        stroke.radius = worldRadius(records[i], edge);
        stroke.length = strokes::length(records[i].points, records[i].closed);
        stroke.closed = records[i].closed;
        // The numbers are also given for a stroke that had no effect: they then show what the mesh does by itself.
        if (StrokePlan::OtherSide != plans[i].fate && StrokePlan::TooShort != plans[i].fate)
            stroke.pieces = plans[i].pieces;
        stroke.whole.push_back(wholeStroke(records[i]));
    }
    const std::vector<StrokeMetrics> metrics = measureStrokes(strokeInputs, result, edge, output.medianEdge, &input);
    std::vector<StrokeVerdict> verdicts(records.size());
    size_t notFollowed = 0;
    for (size_t i = 0; i < records.size(); ++i) {
        verdicts[i] = judgeStroke(records[i], plans[i], metrics[i]);
        notFollowed += std::string("not_followed") == verdicts[i].status ? 1 : 0;
    }
    double asymmetry = 0.0;
    bool oneSided = false;
    if (options.symmetry && !measureOnly) {
        std::vector<double> distances;
        asymmetry = symmetry::asymmetry(samples, plane, &input, &distances);
        oneSided = symmetry::oneSided(samples, distances, plane, &input, std::max(output.medianEdge, 0.01 * cleaned.keptDiagonal));
    }

    // --- warnings ------------------------------------------------------------------------------------------------------
    if (!measureOnly && std::abs(error) > kCountWarning)
        events::warning("count_off_target", std::to_string(faces) + " faces instead of " + std::to_string(options.targetQuads));
    const bool largePatch = !lostPatches.empty() && lostPatches.front().areaRatio > kPatchWarning;
    if (ratio < kCoverageWarning || largePatch) {
        const long percent = std::lround(100.0 * (1.0 - ratio));
        events::warning("low_coverage", percent >= 1 ? std::to_string(percent) + "% of the source is not covered by the result" : "A part of the source is not covered by the result");
    }
    const size_t lostParts = (size_t)std::count_if(lostIslands.begin(), lostIslands.end(), [](const LostIsland& island) { return !island.skipped; });
    if (lostParts > 0)
        events::warning("islands_lost", std::to_string(lostParts) + (1 == lostParts ? " part of the source is missing" : " parts of the source are missing"));
    // Counted once, for the warning and for output.new_boundary_loops of the report (ENGINE_CONTRACT 7.2 and 7.4).
    const size_t newOpenings = output.boundaryEdges > 0 ? countNewOpenings(cleaned, result, output.medianEdge) : 0;
    if (newOpenings > 0)
        events::warning("new_openings", "The result has openings that the source does not have");
    if (chosen.sharpEdgesDropped > 0)
        events::warning("sharp_edges_dropped", 1 == chosen.sharpEdgesDropped ? "Sharp edges were not kept on one part of the model" : "Sharp edges were not kept on " + std::to_string(chosen.sharpEdgesDropped) + " parts of the model");
    if (output.nonmanifoldEdges > 0)
        events::warning("nonmanifold_output", std::to_string(output.nonmanifoldEdges) + " edges of the result have more than two faces");
    if (notFollowed > 0)
        events::warning("strokes_not_followed", std::to_string(notFollowed) + (1 == notFollowed ? " stroke was not followed" : " strokes were not followed"));
    if (options.symmetry && !measureOnly && (asymmetry > kAsymmetryWarning || oneSided))
        events::warning("asymmetric_source", "The source is not symmetric; the mirrored side may not fit");
    const bool incomplete = ratio < options.minCoverage;

    // --- report --------------------------------------------------------------------------------------------------------
    std::vector<std::string> warningList, strokeList, solveList, islandList, patchList;
    for (const auto& warning : events::warnings())
        warningList.push_back(JsonObject().text("code", warning.first).text("message", warning.second).str());
    for (size_t i = 0; i < records.size(); ++i) {
        const GuideRecord& record = records[i];
        const StrokeMetrics& m = metrics[i];
        strokeList.push_back(JsonObject()
                                 .count("index", i)
                                 .count("id", record.id)
                                 .text("type", strokeTypeName(record.type))
                                 .flag("mirrored", record.mirrored)
                                 .text("status", verdicts[i].status)
                                 .text("reason", verdicts[i].reason)
                                 .number("length", strokeInputs[i].length)
                                 .number("length_in_edges", strokeInputs[i].length / edge)
                                 .optional("flow_error_deg", m.hasFlowError, m.flowError)
                                 .optional("loop_coverage", m.hasLoopCoverage, m.loopCoverage)
                                 .optional("size_requested", StrokeDensity == record.type, record.sizeMultiplier)
                                 .optional("size_achieved", m.hasSize, m.sizeAchieved)
                                 .str());
    }
    for (const FitSolve& one : solves)
        solveList.push_back(JsonObject().count("working_triangles", one.workingTriangles).number("scaling", one.scaling).count("faces", one.faces).str());
    for (size_t i = 0; i < lostIslands.size() && i < kListLimit; ++i)
        islandList.push_back(JsonObject().raw("center", point(lostIslands[i].centre)).number("area_ratio", lostIslands[i].areaRatio).number("coverage", lostIslands[i].coverage).str());
    for (size_t i = 0; i < lostPatches.size() && i < kListLimit; ++i)
        patchList.push_back(JsonObject().raw("center", point(lostPatches[i].centre)).number("area_ratio", lostPatches[i].areaRatio).str());

    JsonObject report;
    report.count("schema", 1).text("tool", kToolName).text("version", kToolVersion).text("core", kCoreName).text("status", incomplete ? "incomplete" : "ok");
    report.raw("warnings", json::array(warningList));
    report.number("seconds", std::chrono::duration<double>(Clock::now() - started).count());
    report.raw("input", JsonObject()
                            .count("vertices", cleaned.inputVertices)
                            .count("triangles", cleaned.inputTriangles)
                            .count("used_triangles", cleaned.triangles.size())
                            .count("welded_vertices", cleaned.weldedVertices)
                            .count("removed_degenerate", cleaned.removedDegenerate)
                            .count("removed_duplicate", cleaned.removedDuplicate)
                            .count("reoriented", cleaned.reoriented)
                            .count("nonmanifold_edges", cleaned.nonmanifoldEdges)
                            .count("islands", cleaned.islands.size())
                            .count("islands_skipped", cleaned.skippedIslands)
                            .count("boundary_loops", cleaned.boundaryLoops)
                            .number("area", cleaned.area)
                            .number("diagonal", cleaned.diagonal)
                            .str());
    report.raw("output", JsonObject()
                             .count("vertices", result.vertices.size())
                             .count("faces", faces)
                             .count("quads", quads)
                             .count("tris", faces - quads)
                             .number("quad_ratio", (double)quads / (double)faces)
                             .count("irregular_vertices", output.irregularVertices)
                             .count("boundary_edges", output.boundaryEdges)
                             .count("boundary_loops", output.boundaryLoops)
                             .count("new_boundary_loops", newOpenings)
                             .count("nonmanifold_edges", output.nonmanifoldEdges)
                             .count("islands", output.islands)
                             .number("area", output.area)
                             .number("median_edge", output.medianEdge)
                             .count("split_ngons", chosen.splitNgons)
                             .str());
    if (measureOnly) {
        report.null("fit");
    } else {
        report.raw("fit", JsonObject()
                              .count("target", options.targetQuads)
                              .count("achieved", faces)
                              .number("error", error)
                              .flag("within_tolerance", std::abs(error) <= options.fitTolerance)
                              .raw("solves", json::array(solveList))
                              .str());
    }
    report.raw("coverage", JsonObject()
                               .number("ratio", ratio)
                               .number("threshold", options.minCoverage)
                               .raw("lost_islands", json::array(islandList))
                               .raw("lost_patches", json::array(patchList))
                               .str());
    if (measureOnly)
        report.null("symmetry");
    else
        report.raw("symmetry", JsonObject().flag("requested", options.symmetry).flag("applied", symmetric).optional("asymmetry", options.symmetry, asymmetry).str());
    report.raw("strokes", json::array(strokeList));
    const std::string reportText = report.str() + "\n";

    // --- write ---------------------------------------------------------------------------------------------------------
    // Both files are complete before either gets its final name, and a failure leaves neither behind.
    events::progress(0.98, "Writing result");
    const std::string outputPart = options.output + ".part", reportPart = options.report + ".part";
    writeFile(outputPart, serialiseMesh(result));
    try {
        writeFile(reportPart, std::vector<unsigned char>(reportText.begin(), reportText.end()));
        if (!platform::replaceFile(outputPart, options.output))
            throw EngineError(ExitIo, "write_failed", "Cannot replace the output file");
        if (!platform::replaceFile(reportPart, options.report)) {
            platform::removeFile(options.output);
            throw EngineError(ExitIo, "write_failed", "Cannot replace the report file");
        }
    } catch (...) {
        platform::removeFile(outputPart);
        platform::removeFile(reportPart);
        throw;
    }
    events::done(incomplete ? "incomplete" : "ok");
    return incomplete ? ExitIncomplete : ExitOk;
}

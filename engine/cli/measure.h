// SPDX-License-Identifier: MIT
// The measurements of ENGINE_CONTRACT section 7.3, all in world units: topology, coverage with lost patches and lost
// islands, and how well the result follows each stroke.
#pragma once
#include "clean.h"
#include "rpguides.h"
#include "rpmesh.h"
#include "surface_index.h"

#include <cstddef>
#include <cstdint>
#include <memory>
#include <vector>

constexpr size_t kSampleCount = 20000;

// --- topology ----------------------------------------------------------------------------------------------------------

struct Topology {
    size_t boundaryEdges = 0, boundaryLoops = 0, nonmanifoldEdges = 0, islands = 0, irregularVertices = 0;
    double area = 0.0, medianEdge = 0.0;
};

// Islands are connected through edges. Boundary loops are connected sets of boundary edges, so two openings that
// touch in a vertex count as one. Irregular vertices are interior vertices whose valence is not 4.
Topology measureTopology(const Mesh& mesh);

// --- the input surface -------------------------------------------------------------------------------------------------

// Closest-point queries on the cleaned input, debris included. The tree is built at the first question, because a run
// without strokes and without symmetry never asks.
class InputSurface {
public:
    explicit InputSurface(const CleanedMesh& mesh)
        : m_mesh(mesh)
    {
    }
    SurfaceIndex::Hit closest(const Vec3& p, double maxDistance = std::numeric_limits<double>::infinity());
    Vec3 normal(uint32_t triangle) const; // unit
    const CleanedMesh& mesh() const { return m_mesh; }

private:
    const CleanedMesh& m_mesh;
    std::unique_ptr<SurfaceIndex> m_index;
};

// --- coverage ----------------------------------------------------------------------------------------------------------

struct SurfaceSample {
    Vec3 point, normal;
    uint32_t triangle = 0; // of the cleaned mesh
};

// `count` area-weighted points from a fixed pseudo-random sequence, in the order of the triangles.
std::vector<SurfaceSample> sampleSurface(const CleanedMesh& mesh, size_t count = kSampleCount);

// Answers whether a sample of the input is covered: a result face lies within max(median edge, 1% of the diagonal of
// the loose part that the sample lies on) and looks the same way. The part's own diagonal, not that of the file: a
// stray triangle a hundred model sizes away would otherwise make the distance so large that nothing can be missing.
class CoverageProbe {
public:
    // `input` must outlive the probe.
    CoverageProbe(const Mesh& result, double medianEdge, const CleanedMesh& input);
    bool covers(const SurfaceSample& sample) const;

private:
    SurfaceIndex m_index;
    std::vector<Vec3> m_normals;
    const CleanedMesh* m_input = nullptr;
    double m_medianEdge = 0.0;
};

struct Coverage {
    double ratio = 0.0;
    std::vector<char> covered; // per sample
};

Coverage measureCoverage(const std::vector<SurfaceSample>& samples, const CoverageProbe& probe);

struct LostPatch {
    Vec3 centre;
    double areaRatio = 0.0;
};

// Connected groups of uncovered samples of at least 0.2% of the input area, largest first. Two samples belong together
// when they are closer than 4 * sqrt(area / sample count).
std::vector<LostPatch> findLostPatches(const std::vector<SurfaceSample>& samples, const std::vector<char>& covered, double inputArea);

struct LostIsland {
    Vec3 centre;
    double areaRatio = 0.0, coverage = 0.0;
    bool skipped = false;
};

// Islands whose own coverage is below 0.5, largest first, debris included.
//
// A part's own coverage is what the result has of that part, and not what lies near it: a tooth is not covered by
// the gum around it, nor by a crumb that is left of it. So
// - the result is taken apart into its loose pieces (joined through vertices), and a piece smaller than one median
//   edge of the result is a crumb that covers nothing;
// - every other piece belongs to the part of the input that most of its faces are nearest to;
// - a sample of a part is covered by a face of one of its own pieces that looks the same way, within the distance
//   of the coverage, but not farther than 0.15 of the part's own diagonal.
// [Stress corpus, head with 16 teeth, 4 buttons and a ring at 5000 and 20000 quads: by the coverage alone 0 to 9
// parts were named when 10 to 21 had collapsed to crumbs.]
std::vector<LostIsland> findLostIslands(const CleanedMesh& mesh, const std::vector<SurfaceSample>& samples, const Mesh& result, double medianEdge, InputSurface* input);

// --- openings ----------------------------------------------------------------------------------------------------------

// How many boundary loops of the result are no opening of the input (ENGINE_CONTRACT section 7.4, `new_openings`).
// A loop of the result belongs to an opening of the input when at least half of its vertices lie within 1.5 edges
// (the larger of the result's median edge and the loop's own mean edge) of a boundary edge of the cleaned input,
// debris left out. Every other loop is new, and so is every loop but one of several that belong to the same opening
// of the input: a hole torn beside a rim. A loop that belongs to an opening still counts once for every stretch of
// two or more of its vertices in a row that all lie farther away than that: a slit or a bite that runs into the rim.
// Where more than two boundary edges meet in a vertex, the loops that touch there are taken apart first, so a hole
// that reaches the rim with one corner is judged as a loop of its own.
size_t countNewOpenings(const CleanedMesh& input, const Mesh& result, double medianEdge);

// --- strokes -----------------------------------------------------------------------------------------------------------

struct StrokePiece {
    std::vector<Vec3> points, normals;
    bool closed = false;
};

// What is measured for one record of the guides file.
struct StrokeInput {
    StrokeType type = StrokeFlow;
    double radius = 0.0; // world units
    double length = 0.0; // of the whole record
    bool closed = false; // the whole record
    std::vector<StrokePiece> pieces; // the part that the result is compared with; empty when there is none
    std::vector<StrokePiece> whole; // the record as drawn
};

struct StrokeMetrics {
    bool hasFlowError = false, hasLoopCoverage = false, hasSize = false;
    double flowError = 0.0; // degrees
    double loopCoverage = 0.0;
    double sizeAchieved = 0.0;
    bool tooFewQuads = false, conflict = false, offSurface = false;
};

// `nominalEdge` is e = sqrt(area / quads) of the contract; `medianEdge` belongs to the result.
std::vector<StrokeMetrics> measureStrokes(const std::vector<StrokeInput>& strokes, const Mesh& result, double nominalEdge, double medianEdge, InputSurface* input);

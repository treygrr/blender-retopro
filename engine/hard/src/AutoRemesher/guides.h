/*
 *  Copyright (c) 2026 RetoPro contributors. All rights reserved.
 *
 *  Permission is hereby granted, free of charge, to any person obtaining a copy
 *  of this software and associated documentation files (the "Software"), to deal
 *  in the Software without restriction, including without limitation the rights
 *  to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 *  copies of the Software, and to permit persons to whom the Software is
 *  furnished to do so, subject to the following conditions:
 *
 *  The above copyright notice and this permission notice shall be included in all
 *  copies or substantial portions of the Software.
 *
 *  THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 *  IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 *  FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 *  AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 *  LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 *  OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 *  SOFTWARE.
 */
#ifndef AUTO_REMESHER_GUIDES_H
#define AUTO_REMESHER_GUIDES_H
#include <AutoRemesher/Vector3>
#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <unordered_map>
#include <vector>

// Guide strokes inside the core (ARCHITECTURE sections 10.3 and 10.4).
//
//   Flow     the edges near the stroke run along it or across it
//   Loop     one edge loop lies on the stroke; around it the stroke also acts as Flow
//   Density  quads are smaller or larger inside the painted radius
//
// Everything here works on the working mesh of one island, after the isotropic phase.

namespace AutoRemesher {

struct GuideStroke {
    enum Kind { Flow = 0,
        Loop = 1,
        Density = 2 };
    Kind kind = Flow;
    bool closed = false;
    double strength = 1.0; // t, 0..1
    double radius = 0.0; // in the units of the mesh
    double sizeMultiplier = 1.0; // Density only
    std::vector<Vector3> points; // a closed stroke does not repeat its first point
    std::vector<Vector3> normals; // empty, or one per point; a zero vector means unknown
};

// The stroke filter of ENGINE_CONTRACT section 7.3. One round resamples evenly at h / 4 and runs `passes` passes of
// the binomial filter [1/4, 1/2, 1/4]; closed strokes wrap, the ends of open strokes stay. A stroke with fewer than 5
// samples is left as it is. The wrapper measures against the same filter, so the constants are fixed there too.
namespace StrokeFilter {
    const int strongRounds = 2;
    const int strongPasses = 16; // tangents
    const int lightRounds = 1;
    const int lightPasses = 6; // positions of loops
    void apply(std::vector<Vector3>* points, std::vector<Vector3>* normals, bool closed, double h, int rounds, int passes);
    // Evenly spaced samples, about `spacing` apart: the first point stays, and the last one of an open stroke.
    void resample(std::vector<Vector3>* points, std::vector<Vector3>* normals, bool closed, double spacing);
}

// A set of undirected edges given by their two vertex indices. Only looked up, never iterated in hash order.
class EdgeSet {
public:
    static uint64_t key(size_t a, size_t b)
    {
        return a < b ? ((uint64_t)a << 32) | (uint64_t)b : ((uint64_t)b << 32) | (uint64_t)a;
    }
    void insert(size_t a, size_t b) { m_keys.push_back(key(a, b)); }
    void finalize()
    {
        std::sort(m_keys.begin(), m_keys.end());
        m_keys.erase(std::unique(m_keys.begin(), m_keys.end()), m_keys.end());
    }
    bool contains(size_t a, size_t b) const { return std::binary_search(m_keys.begin(), m_keys.end(), key(a, b)); }
    bool empty() const { return m_keys.empty(); }
    size_t size() const { return m_keys.size(); }
    void clear() { m_keys.clear(); }

private:
    std::vector<uint64_t> m_keys;
};

// Closest-point search on a triangle mesh: a bounding box tree with its own copy of the corners.
class TriangleTree {
public:
    static const size_t npos;
    struct Hit {
        size_t face = (size_t)-1;
        Vector3 point;
        double distance = std::numeric_limits<double>::max();
    };

    void build(const std::vector<Vector3>& vertices, const std::vector<std::vector<size_t>>& triangles);
    bool empty() const { return m_nodes.empty(); }
    size_t faceCount() const { return m_normals.size(); }
    const Vector3& normal(size_t face) const { return m_normals[face]; }

    // The nearest point on a face for which accept(face) is true, not farther away than maximumDistance.
    template <class Accept>
    Hit nearest(const Vector3& point, double maximumDistance, const Accept& accept) const
    {
        Hit hit;
        if (m_nodes.empty())
            return hit;
        double best = maximumDistance < 1e150 ? maximumDistance * maximumDistance : std::numeric_limits<double>::max();
        uint32_t stack[96];
        size_t depth = 0;
        stack[depth++] = 0;
        while (depth > 0) {
            const Node& node = m_nodes[stack[--depth]];
            if (boxDistanceSquared(node, point) > best)
                continue;
            if (node.count > 0) {
                for (uint32_t i = node.first; i < node.first + node.count; ++i) {
                    const size_t face = m_order[i];
                    if (!accept(face))
                        continue;
                    const Vector3 candidate = closestPointOnTriangle(point, m_corners[3 * face], m_corners[3 * face + 1], m_corners[3 * face + 2]);
                    const double distanceSquared = (candidate - point).lengthSquared();
                    if (distanceSquared < best || (distanceSquared == best && face < hit.face)) {
                        best = distanceSquared;
                        hit.face = face;
                        hit.point = candidate;
                    }
                }
                continue;
            }
            const double left = boxDistanceSquared(m_nodes[node.left], point);
            const double right = boxDistanceSquared(m_nodes[node.right], point);
            // The nearer child is popped first.
            if (left <= right) {
                if (right <= best && depth < 95)
                    stack[depth++] = node.right;
                if (left <= best && depth < 95)
                    stack[depth++] = node.left;
            } else {
                if (left <= best && depth < 95)
                    stack[depth++] = node.left;
                if (right <= best && depth < 95)
                    stack[depth++] = node.right;
            }
        }
        if (hit.face != (size_t)-1)
            hit.distance = std::sqrt(best);
        return hit;
    }

    Hit nearest(const Vector3& point, double maximumDistance = std::numeric_limits<double>::max()) const
    {
        return nearest(point, maximumDistance, [](size_t) { return true; });
    }

    static Vector3 closestPointOnTriangle(const Vector3& p, const Vector3& a, const Vector3& b, const Vector3& c);

private:
    struct Node {
        double lower[3];
        double upper[3];
        uint32_t left = 0, right = 0; // inner node
        uint32_t first = 0, count = 0; // leaf when count > 0
    };
    static double boxDistanceSquared(const Node& node, const Vector3& p)
    {
        double sum = 0.0;
        for (size_t i = 0; i < 3; ++i) {
            const double d = p[i] < node.lower[i] ? node.lower[i] - p[i] : p[i] > node.upper[i] ? p[i] - node.upper[i] : 0.0;
            sum += d * d;
        }
        return sum;
    }
    uint32_t buildNode(uint32_t first, uint32_t count, std::vector<Vector3>& centers, size_t depth);

    std::vector<Node> m_nodes;
    std::vector<uint32_t> m_order;
    std::vector<Vector3> m_corners;
    std::vector<Vector3> m_normals;
};

// A polyline with arc lengths: the closest point and the point at a given arc length.
class GuideCurve {
public:
    GuideCurve() { }
    GuideCurve(const std::vector<Vector3>& points, bool closed);
    bool empty() const { return m_points.size() < 2; }
    bool closed() const { return m_closed; }
    double length() const { return m_length; }
    size_t segmentCount() const { return m_points.size() < 2 ? 0 : m_closed ? m_points.size() : m_points.size() - 1; }
    const std::vector<Vector3>& points() const { return m_points; }
    // Distance to the curve; *arc gets the arc length of the closest point.
    double closest(const Vector3& point, double* arc, Vector3* closestPoint = nullptr) const;
    Vector3 pointAt(double arc) const;
    Vector3 tangentAt(double arc) const;
    double arcOfPoint(size_t index) const { return m_arc[index]; }

private:
    std::vector<Vector3> m_points;
    std::vector<double> m_arc; // arc length at each point; one more entry than points when closed
    bool m_closed = false;
    double m_length = 0.0;
};

// What the strokes ask of each face of a working mesh.
struct FaceGuides {
    std::vector<Vector3> direction; // unit vector in the face plane; zero where no stroke reaches
    std::vector<double> coherence; // length of the sum of t * falloff over all strokes, as 4-RoSy vectors
    std::vector<double> influence; // the largest t * falloff of any stroke
    bool empty() const { return direction.empty(); }
};

// A curve that output vertices may only slide along: an embedded loop or a chain of sharp edges.
struct HeldCurve {
    std::vector<Vector3> points;
    bool closed = false;
    bool loop = false; // an embedded loop stroke; false for a chain of sharp edges
};

// Moves the points of a polyline, which lie on `curve` at the arc lengths `arcs` (ascending; for a closed polyline
// they may run past the length of the curve), to where the polyline as a whole fits the curve best. `fixed` points
// stay, and no point moves farther than its `limit`. The result is not on the surface any more.
void fitPolylineToCurve(const GuideCurve& curve, bool closed, const std::vector<double>& arcs, const std::vector<char>& fixed,
    const std::vector<double>& limit, std::vector<Vector3>* points);

// All that the solve of one island takes from the Flow and Loop strokes. It depends only on the working mesh and
// the strokes, so it is made once per working mesh.
struct IslandGuides {
    std::vector<Vector3> vertices; // the working mesh with the loops embedded; empty when no loop was embedded
    FaceGuides faces;
    EdgeSet loopEdges; // edges of the working mesh that lie on a loop stroke
    std::vector<HeldCurve> loopCurves;
    size_t loopsAsked = 0, loopsEmbedded = 0;
    bool any() const { return !faces.empty() || !loopEdges.empty(); }
};

// What one solve of one island takes from the guides. The mapping of ARCHITECTURE section 10.3, with
// s = strength, stroke strength t and falloff f = (1 - (d / r)^2)^2:
//   influence  = t * f                      damping, freezing (above 0.25) and boost
//   row weight = 0.1 * 300^s * influence    0.8 gives 9.6
//   boost      = 10 * s^5.4                 0.8 gives 3.0
struct SolveGuides {
    const FaceGuides* faces = nullptr; // Flow, and Loop strokes acting as Flow around themselves
    const EdgeSet* loopEdges = nullptr; // edges of embedded loops: hard edges
    double strength = 0.0; // s, 0..1; 0 switches Flow and Loop off
    const std::vector<double>* vertexLogSize = nullptr; // painted log size at each vertex; null without Density
    double sizeFactor = 1.0; // the quad size at a point is sizeFactor * exp(log size)
    double baseEdge = 0.0; // the edge that scaling 1 stands for; 0 = the average edge of this island

    bool hasFlow(size_t faceCount) const
    {
        return strength > 0.0 && nullptr != faces && faces->direction.size() == faceCount && 0 != faceCount;
    }
    bool hasLoops() const { return strength > 0.0 && nullptr != loopEdges && !loopEdges->empty(); }
    bool hasSizes(size_t vertexCount) const
    {
        return nullptr != vertexLogSize && vertexLogSize->size() == vertexCount && 0 != vertexCount;
    }
    static double freezeInfluence() { return 0.25; }
    double rowWeight(size_t face) const
    {
        return 0.1 * std::pow(300.0, strength) * std::min(1.0, faces->coherence[face]);
    }
    double boost() const { return 10.0 * std::pow(strength, 5.4); }
};

// Flow and Loop strokes cut into the parts that lie on each island: every sample belongs to the island with the
// nearest accepted face, and a stroke is split where that changes. `faceIsland` gives the island of each face of
// the tree's mesh. Samples farther from every surface than their radius plus `reach` belong to no island.
void assignStrokesToIslands(const TriangleTree& tree, const std::vector<size_t>& faceIsland, size_t islandCount,
    const std::vector<GuideStroke>& strokes, double reach, std::vector<std::vector<GuideStroke>>* islandStrokes);

// Projects the strokes of one island on its working mesh and embeds its loop strokes. `h` is the length the
// stroke filter works with: the average edge of the whole working mesh.
void prepareIslandGuides(const std::vector<Vector3>& vertices, const std::vector<std::vector<size_t>>& triangles,
    const std::vector<GuideStroke>& strokes, double h, double sharpEdgeDegrees, IslandGuides* guides);

// The painted size, ARCHITECTURE section 10.4: log size(p) = min over finer strokes + max over coarser strokes of
// t * w * ln m, with w = 1 - smoothstep(0.8 R, 1.2 R, d).
class DensityField {
public:
    explicit DensityField(const std::vector<GuideStroke>& strokes);
    bool empty() const { return m_strokes.empty(); }
    // `normal` may be zero: then no sample is skipped for facing the other way.
    double logSize(const Vector3& point, const Vector3& normal) const;

private:
    struct Painted {
        std::vector<Vector3> points, normals;
        double radius = 0.0, logMultiplier = 0.0;
        Vector3 lower, upper;
    };
    std::vector<Painted> m_strokes;
};

// Finer working mesh around small closed loops, so that the loop has enough vertices to lie on and the field
// inside it has enough faces to turn: the factor for the target edge length at a point, 1 away from such loops.
class LoopRefinement {
public:
    // `edge` is the uniform target edge length of the working mesh.
    LoopRefinement(const std::vector<GuideStroke>& strokes, double edge);
    bool empty() const { return m_loops.empty(); }
    size_t loopCount() const { return m_loops.size(); }
    const std::vector<Vector3>& loopPoints(size_t index) const { return m_loops[index].points; }
    // The factor that loop `index` alone asks for at `point`.
    double factor(size_t index, const Vector3& point) const;

private:
    struct Ring {
        std::vector<Vector3> points;
        double factor = 1.0, inner = 0.0, outer = 0.0;
        Vector3 lower, upper;
    };
    std::vector<Ring> m_loops;
};

// Chains of sharp edges and of boundary edges of a working mesh, as curves to hold output vertices on.
void collectFeatureCurves(const std::vector<Vector3>& vertices, const std::vector<std::vector<size_t>>& triangles,
    double sharpEdgeDegrees, std::vector<HeldCurve>* curves);

// Line segments in a hash grid, for "which held curve is this point on". Only looked up.
class SegmentGrid {
public:
    // Lookups are exact for tolerances up to `margin`.
    void build(const std::vector<HeldCurve>& curves, double cellSize, double margin);
    bool empty() const { return m_segments.empty(); }
    double margin() const { return m_margin; }
    // The curve within `tolerance` of the point, or -1; -2 when two different curves are that close (a crossing).
    // *arc gets the arc length on that curve, *closest the nearest point of it.
    int curveAt(const Vector3& point, double tolerance, double* arc = nullptr, Vector3* closest = nullptr) const;
    // True when any segment is within `tolerance` of the point.
    bool near(const Vector3& point, double tolerance) const { return -1 != curveAt(point, tolerance); }
    // The nearest point of any segment within `reach` of the point, whatever curve it belongs to; false when
    // there is none. Of two segments at the same distance the one that was added first counts.
    bool closestPoint(const Vector3& point, double reach, Vector3* closest, double* distance = nullptr) const;
    const GuideCurve& curve(size_t index) const { return m_curves[index]; }
    size_t curveCount() const { return m_curves.size(); }
    bool isLoop(size_t index) const { return m_loop[index]; }

private:
    struct Segment {
        Vector3 a, b;
        int curve;
        double arc; // at a
    };
    static uint64_t cellKey(long x, long y, long z)
    {
        return ((uint64_t)(x & 0x1fffff) << 42) | ((uint64_t)(y & 0x1fffff) << 21) | (uint64_t)(z & 0x1fffff);
    }
    std::vector<Segment> m_segments;
    std::vector<GuideCurve> m_curves;
    std::vector<char> m_loop;
    std::unordered_map<uint64_t, std::vector<uint32_t>> m_cells;
    double m_cellSize = 1.0, m_margin = 0.0;
};

}

#endif

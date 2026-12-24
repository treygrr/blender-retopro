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
#include <AutoRemesher/Guides>
#include <AutoRemesher/SurfaceMesh>
#include <cmath>
#include <functional>
#include <queue>

namespace AutoRemesher {

const size_t TriangleTree::npos = (size_t)-1;

namespace {

    const size_t none = (size_t)-1;

    double clamp01(double value)
    {
        return value < 0.0 ? 0.0 : value > 1.0 ? 1.0 : value;
    }

    // The point of segment ab closest to p, as the ratio along the segment.
    double closestRatioOnSegment(const Vector3& p, const Vector3& a, const Vector3& b)
    {
        const Vector3 ab = b - a;
        const double lengthSquared = ab.lengthSquared();
        if (lengthSquared <= 0.0)
            return 0.0;
        return clamp01(Vector3::dotProduct(p - a, ab) / lengthSquared);
    }

    Vector3 unitOr(const Vector3& vector, const Vector3& fallback)
    {
        const double length = vector.length();
        return length > 1e-300 ? vector / length : fallback;
    }

}

// ---------------------------------------------------------------------------------------------------------------
// Stroke filter

void StrokeFilter::resample(std::vector<Vector3>* points, std::vector<Vector3>* normals, bool closed, double spacing)
{
    const size_t n = points->size();
    if (n < 2 || !(spacing > 0.0))
        return;
    const bool hasNormals = nullptr != normals && normals->size() == n;
    const size_t segments = closed ? n : n - 1;
    std::vector<double> arc(segments + 1, 0.0);
    for (size_t i = 0; i < segments; ++i)
        arc[i + 1] = arc[i] + ((*points)[(i + 1) % n] - (*points)[i]).length();
    const double length = arc[segments];
    if (!(length > 0.0))
        return;
    const size_t pieces = std::max<size_t>(1, (size_t)std::floor(length / spacing + 0.5));
    const size_t count = closed ? pieces : pieces + 1;
    std::vector<Vector3> resampled(count), resampledNormals(hasNormals ? count : 0);
    size_t segment = 0;
    for (size_t k = 0; k < count; ++k) {
        const double s = length * (double)k / (double)pieces;
        while (segment + 1 < segments && arc[segment + 1] < s)
            ++segment;
        const double span = arc[segment + 1] - arc[segment];
        const double t = span > 0.0 ? clamp01((s - arc[segment]) / span) : 0.0;
        const size_t next = (segment + 1) % n;
        resampled[k] = (*points)[segment] * (1.0 - t) + (*points)[next] * t;
        if (hasNormals)
            resampledNormals[k] = (*normals)[segment] * (1.0 - t) + (*normals)[next] * t;
    }
    resampled.front() = points->front();
    if (!closed)
        resampled.back() = points->back();
    points->swap(resampled);
    if (hasNormals) {
        for (auto& normal : resampledNormals)
            normal.normalize();
        normals->swap(resampledNormals);
    }
}

void StrokeFilter::apply(std::vector<Vector3>* points, std::vector<Vector3>* normals, bool closed, double h, int rounds, int passes)
{
    if (nullptr == points || !(h > 0.0))
        return;
    for (int round = 0; round < rounds; ++round) {
        std::vector<Vector3> positions = *points;
        const bool hasNormals = nullptr != normals && normals->size() == points->size();
        std::vector<Vector3> directions;
        if (hasNormals)
            directions = *normals;
        resample(&positions, hasNormals ? &directions : nullptr, closed, h / 4.0);
        const size_t n = positions.size();
        if (n < 5)
            return; // left as it is
        std::vector<Vector3> next(n);
        const auto binomial = [&](std::vector<Vector3>& values) {
            for (int pass = 0; pass < passes; ++pass) {
                if (closed) {
                    for (size_t i = 0; i < n; ++i)
                        next[i] = values[(i + n - 1) % n] * 0.25 + values[i] * 0.5 + values[(i + 1) % n] * 0.25;
                } else {
                    next[0] = values[0];
                    next[n - 1] = values[n - 1];
                    for (size_t i = 1; i + 1 < n; ++i)
                        next[i] = values[i - 1] * 0.25 + values[i] * 0.5 + values[i + 1] * 0.25;
                }
                values.swap(next);
            }
        };
        binomial(positions);
        points->swap(positions);
        if (hasNormals) {
            binomial(directions);
            for (auto& direction : directions)
                direction.normalize();
            normals->swap(directions);
        }
    }
}

// ---------------------------------------------------------------------------------------------------------------
// Box tree

Vector3 TriangleTree::closestPointOnTriangle(const Vector3& p, const Vector3& a, const Vector3& b, const Vector3& c)
{
    const Vector3 ab = b - a, ac = c - a, ap = p - a;
    const double d1 = Vector3::dotProduct(ab, ap), d2 = Vector3::dotProduct(ac, ap);
    if (d1 <= 0.0 && d2 <= 0.0)
        return a;
    const Vector3 bp = p - b;
    const double d3 = Vector3::dotProduct(ab, bp), d4 = Vector3::dotProduct(ac, bp);
    if (d3 >= 0.0 && d4 <= d3)
        return b;
    const double vc = d1 * d4 - d3 * d2;
    if (vc <= 0.0 && d1 >= 0.0 && d3 <= 0.0) {
        const double denominator = d1 - d3;
        return a + ab * (0.0 != denominator ? d1 / denominator : 0.0);
    }
    const Vector3 cp = p - c;
    const double d5 = Vector3::dotProduct(ab, cp), d6 = Vector3::dotProduct(ac, cp);
    if (d6 >= 0.0 && d5 <= d6)
        return c;
    const double vb = d5 * d2 - d1 * d6;
    if (vb <= 0.0 && d2 >= 0.0 && d6 <= 0.0) {
        const double denominator = d2 - d6;
        return a + ac * (0.0 != denominator ? d2 / denominator : 0.0);
    }
    const double va = d3 * d6 - d5 * d4;
    if (va <= 0.0 && (d4 - d3) >= 0.0 && (d5 - d6) >= 0.0) {
        const double denominator = (d4 - d3) + (d5 - d6);
        return b + (c - b) * (0.0 != denominator ? (d4 - d3) / denominator : 0.0);
    }
    const double denominator = va + vb + vc;
    if (0.0 == denominator)
        return a;
    return a + ab * (vb / denominator) + ac * (vc / denominator);
}

void TriangleTree::build(const std::vector<Vector3>& vertices, const std::vector<std::vector<size_t>>& triangles)
{
    m_nodes.clear();
    m_order.clear();
    m_corners.clear();
    m_normals.clear();
    const size_t faces = triangles.size();
    if (0 == faces || faces >= 0x7fffffffu)
        return;
    m_corners.reserve(3 * faces);
    m_normals.reserve(faces);
    std::vector<Vector3> centers(faces);
    for (size_t f = 0; f < faces; ++f) {
        const auto& triangle = triangles[f];
        for (size_t k = 0; k < 3; ++k)
            m_corners.push_back(vertices[triangle[k]]);
        m_normals.push_back(Vector3::normal(m_corners[3 * f], m_corners[3 * f + 1], m_corners[3 * f + 2]));
        centers[f] = (m_corners[3 * f] + m_corners[3 * f + 1] + m_corners[3 * f + 2]) / 3.0;
    }
    m_order.resize(faces);
    for (size_t f = 0; f < faces; ++f)
        m_order[f] = (uint32_t)f;
    m_nodes.reserve(faces / 2 + 16);
    buildNode(0, (uint32_t)faces, centers, 0);
}

uint32_t TriangleTree::buildNode(uint32_t first, uint32_t count, std::vector<Vector3>& centers, size_t depth)
{
    const uint32_t index = (uint32_t)m_nodes.size();
    m_nodes.push_back(Node());
    Node node;
    for (size_t i = 0; i < 3; ++i) {
        node.lower[i] = std::numeric_limits<double>::max();
        node.upper[i] = std::numeric_limits<double>::lowest();
    }
    double centerLower[3] = { node.lower[0], node.lower[1], node.lower[2] };
    double centerUpper[3] = { node.upper[0], node.upper[1], node.upper[2] };
    for (uint32_t i = first; i < first + count; ++i) {
        const size_t face = m_order[i];
        for (size_t k = 0; k < 3; ++k) {
            const Vector3& corner = m_corners[3 * face + k];
            for (size_t axis = 0; axis < 3; ++axis) {
                node.lower[axis] = std::min(node.lower[axis], corner[axis]);
                node.upper[axis] = std::max(node.upper[axis], corner[axis]);
            }
        }
        for (size_t axis = 0; axis < 3; ++axis) {
            centerLower[axis] = std::min(centerLower[axis], centers[face][axis]);
            centerUpper[axis] = std::max(centerUpper[axis], centers[face][axis]);
        }
    }
    const uint32_t leafSize = 8;
    if (count <= leafSize || depth >= 60) {
        node.first = first;
        node.count = count;
        m_nodes[index] = node;
        return index;
    }
    size_t axis = 0;
    for (size_t i = 1; i < 3; ++i)
        if (centerUpper[i] - centerLower[i] > centerUpper[axis] - centerLower[axis])
            axis = i;
    const uint32_t half = count / 2;
    // The face index breaks ties, so the tree does not depend on how the library orders equal keys.
    std::nth_element(m_order.begin() + first, m_order.begin() + first + half, m_order.begin() + first + count,
        [&](uint32_t a, uint32_t b) {
            const double x = centers[a][axis], y = centers[b][axis];
            return x < y || (x == y && a < b);
        });
    const uint32_t left = buildNode(first, half, centers, depth + 1);
    const uint32_t right = buildNode(first + half, count - half, centers, depth + 1);
    node.left = left;
    node.right = right;
    node.count = 0;
    m_nodes[index] = node;
    return index;
}

// ---------------------------------------------------------------------------------------------------------------
// Curves

GuideCurve::GuideCurve(const std::vector<Vector3>& points, bool closed)
    : m_points(points)
    , m_closed(closed && points.size() >= 3)
{
    const size_t segments = segmentCount();
    m_arc.assign(segments + 1, 0.0);
    for (size_t i = 0; i < segments; ++i)
        m_arc[i + 1] = m_arc[i] + (m_points[(i + 1) % m_points.size()] - m_points[i]).length();
    m_length = m_arc[segments];
}

double GuideCurve::closest(const Vector3& point, double* arc, Vector3* closestPoint) const
{
    const size_t segments = segmentCount();
    double best = std::numeric_limits<double>::max();
    double bestArc = 0.0;
    Vector3 bestPoint = m_points.empty() ? Vector3() : m_points[0];
    for (size_t i = 0; i < segments; ++i) {
        const Vector3& a = m_points[i];
        const Vector3& b = m_points[(i + 1) % m_points.size()];
        const double t = closestRatioOnSegment(point, a, b);
        const Vector3 candidate = a + (b - a) * t;
        const double distanceSquared = (candidate - point).lengthSquared();
        if (distanceSquared < best) {
            best = distanceSquared;
            bestArc = m_arc[i] + (m_arc[i + 1] - m_arc[i]) * t;
            bestPoint = candidate;
        }
    }
    if (0 == segments && !m_points.empty())
        best = (m_points[0] - point).lengthSquared();
    if (nullptr != arc)
        *arc = bestArc;
    if (nullptr != closestPoint)
        *closestPoint = bestPoint;
    return std::sqrt(best);
}

Vector3 GuideCurve::pointAt(double arc) const
{
    const size_t segments = segmentCount();
    if (0 == segments)
        return m_points.empty() ? Vector3() : m_points[0];
    if (m_closed && m_length > 0.0) {
        arc = std::fmod(arc, m_length);
        if (arc < 0.0)
            arc += m_length;
    }
    if (arc <= 0.0)
        return m_points[0];
    if (arc >= m_length)
        return m_points[m_closed ? 0 : m_points.size() - 1];
    const size_t upper = (size_t)(std::upper_bound(m_arc.begin(), m_arc.end(), arc) - m_arc.begin());
    const size_t i = std::min(segments - 1, upper > 0 ? upper - 1 : 0);
    const double span = m_arc[i + 1] - m_arc[i];
    const double t = span > 0.0 ? clamp01((arc - m_arc[i]) / span) : 0.0;
    return m_points[i] + (m_points[(i + 1) % m_points.size()] - m_points[i]) * t;
}

Vector3 GuideCurve::tangentAt(double arc) const
{
    const size_t segments = segmentCount();
    if (0 == segments)
        return Vector3(1, 0, 0);
    if (m_closed && m_length > 0.0) {
        arc = std::fmod(arc, m_length);
        if (arc < 0.0)
            arc += m_length;
    }
    const size_t upper = (size_t)(std::upper_bound(m_arc.begin(), m_arc.end(), arc) - m_arc.begin());
    const size_t i = std::min(segments - 1, upper > 0 ? upper - 1 : 0);
    return unitOr(m_points[(i + 1) % m_points.size()] - m_points[i], Vector3(1, 0, 0));
}

// ---------------------------------------------------------------------------------------------------------------
// Islands

void assignStrokesToIslands(const TriangleTree& tree, const std::vector<size_t>& faceIsland, size_t islandCount,
    const std::vector<GuideStroke>& strokes, double reach, std::vector<std::vector<GuideStroke>>* islandStrokes)
{
    islandStrokes->assign(islandCount, std::vector<GuideStroke>());
    if (tree.empty())
        return;
    for (const GuideStroke& stroke : strokes) {
        const size_t n = stroke.points.size();
        if (GuideStroke::Density == stroke.kind || n < 2 || !(stroke.strength > 0.0) || !(stroke.radius > 0.0))
            continue;
        const bool hasNormals = stroke.normals.size() == n;
        std::vector<size_t> island(n, none);
        for (size_t i = 0; i < n; ++i) {
            const Vector3 normal = hasNormals ? stroke.normals[i] : Vector3();
            const bool known = normal.lengthSquared() > 1e-12;
            // A face whose normal opposes the normal of the sample is not a candidate.
            const TriangleTree::Hit hit = tree.nearest(stroke.points[i], stroke.radius + reach, [&](size_t face) {
                return !known || Vector3::dotProduct(tree.normal(face), normal) >= 0.0;
            });
            if (none != hit.face)
                island[i] = faceIsland[hit.face];
        }
        const auto emit = [&](size_t first, size_t count, bool closed) {
            // `first` may run past n for a closed stroke that was turned to start where the island changes.
            const size_t target = island[first % n];
            if (none == target || count < 2)
                return;
            GuideStroke piece;
            piece.kind = stroke.kind;
            piece.closed = closed;
            piece.strength = stroke.strength;
            piece.radius = stroke.radius;
            piece.sizeMultiplier = stroke.sizeMultiplier;
            for (size_t k = 0; k < count; ++k) {
                piece.points.push_back(stroke.points[(first + k) % n]);
                if (hasNormals)
                    piece.normals.push_back(stroke.normals[(first + k) % n]);
            }
            (*islandStrokes)[target].push_back(std::move(piece));
        };
        size_t start = 0;
        bool uniform = true;
        for (size_t i = 1; i < n; ++i)
            if (island[i] != island[0]) {
                uniform = false;
                if (stroke.closed && 0 == start)
                    start = i;
            }
        if (uniform) {
            emit(0, n, stroke.closed);
            continue;
        }
        // Runs of one island. A closed stroke starts at its first change, so that no run is cut in two at point 0.
        if (!stroke.closed)
            start = 0;
        size_t runStart = start;
        for (size_t k = 1; k <= n; ++k) {
            const size_t i = start + k;
            if (k == n || island[i % n] != island[runStart % n]) {
                emit(runStart, i - runStart, false);
                runStart = i;
            }
        }
    }
}

// ---------------------------------------------------------------------------------------------------------------
// Density

DensityField::DensityField(const std::vector<GuideStroke>& strokes)
{
    for (const GuideStroke& stroke : strokes) {
        if (GuideStroke::Density != stroke.kind || stroke.points.empty())
            continue;
        if (!(stroke.radius > 0.0) || !(stroke.sizeMultiplier > 0.0) || !(stroke.strength > 0.0))
            continue;
        const double logMultiplier = std::min(1.0, stroke.strength) * std::log(stroke.sizeMultiplier);
        if (0.0 == logMultiplier)
            continue;
        Painted painted;
        painted.points = stroke.points;
        if (stroke.normals.size() == stroke.points.size())
            painted.normals = stroke.normals;
        painted.radius = stroke.radius;
        painted.logMultiplier = logMultiplier;
        painted.lower = painted.upper = stroke.points[0];
        for (const Vector3& point : stroke.points)
            for (size_t axis = 0; axis < 3; ++axis) {
                painted.lower[axis] = std::min(painted.lower[axis], point[axis]);
                painted.upper[axis] = std::max(painted.upper[axis], point[axis]);
            }
        m_strokes.push_back(std::move(painted));
    }
}

double DensityField::logSize(const Vector3& point, const Vector3& normal) const
{
    double finer = 0.0, coarser = 0.0;
    const bool facing = normal.lengthSquared() > 1e-12;
    for (const Painted& painted : m_strokes) {
        const double reach = 1.2 * painted.radius;
        bool outside = false;
        for (size_t axis = 0; axis < 3 && !outside; ++axis)
            outside = point[axis] < painted.lower[axis] - reach || point[axis] > painted.upper[axis] + reach;
        if (outside)
            continue;
        const size_t n = painted.points.size();
        const bool hasNormals = painted.normals.size() == n;
        // A sample whose normal opposes the surface normal here paints the other side of a thin part.
        const auto skipped = [&](size_t i) {
            return facing && hasNormals && painted.normals[i].lengthSquared() > 1e-12
                && Vector3::dotProduct(painted.normals[i], normal) < 0.0;
        };
        double best = std::numeric_limits<double>::max();
        if (1 == n) {
            if (!skipped(0))
                best = (painted.points[0] - point).lengthSquared();
        } else {
            for (size_t i = 0; i + 1 < n; ++i) {
                const bool first = !skipped(i), second = !skipped(i + 1);
                if (!first && !second)
                    continue;
                // With one end facing away only the other end counts.
                const double t = first && second ? closestRatioOnSegment(point, painted.points[i], painted.points[i + 1]) : first ? 0.0 : 1.0;
                const Vector3 candidate = painted.points[i] + (painted.points[i + 1] - painted.points[i]) * t;
                best = std::min(best, (candidate - point).lengthSquared());
            }
        }
        if (best >= reach * reach)
            continue;
        const double d = std::sqrt(best);
        double x = clamp01((d - 0.8 * painted.radius) / (0.4 * painted.radius));
        const double w = 1.0 - x * x * (3.0 - 2.0 * x);
        const double value = w * painted.logMultiplier;
        if (value < 0.0)
            finer = std::min(finer, value);
        else
            coarser = std::max(coarser, value);
    }
    return finer + coarser;
}

// ---------------------------------------------------------------------------------------------------------------
// Refinement around small loops

LoopRefinement::LoopRefinement(const std::vector<GuideStroke>& strokes, double edge)
{
    // A closed loop wants about this many edges of the working mesh along it. Measured on rings with a radius
    // of 1.5 to 3.6 quad edges on a sphere and a head: none, 16, 19, 22, 28 and 36 covered 0.85, 0.97, 0.99,
    // 0.97, 0.95 and 0.93 of them (mean of the medians), and the worst rings were best at 22. A finer working mesh
    // along every loop was measured too, on 24 hand-drawn ones: 0.847 for 0.843 at 0.6 of the edge, 0.824 at 0.45.
    const double wantedEdges = 22.0;
    const double smallestFactor = 0.3;
    if (!(edge > 0.0) || !(wantedEdges > 0.0))
        return;
    for (const GuideStroke& stroke : strokes) {
        if (GuideStroke::Loop != stroke.kind || !stroke.closed || stroke.points.size() < 3 || !(stroke.strength > 0.0))
            continue;
        const GuideCurve curve(stroke.points, true);
        const double factor = curve.length() / wantedEdges / edge;
        if (factor >= 1.0 || !(curve.length() > 0.0))
            continue;
        Ring ring;
        ring.points = stroke.points;
        ring.factor = std::max(smallestFactor, factor);
        // Everything inside a ring of this size is closer to it than its own radius.
        ring.inner = curve.length() / (2.0 * M_PI) + edge;
        ring.outer = ring.inner + 3.0 * edge;
        ring.lower = ring.upper = stroke.points[0];
        for (const Vector3& point : stroke.points)
            for (size_t axis = 0; axis < 3; ++axis) {
                ring.lower[axis] = std::min(ring.lower[axis], point[axis]);
                ring.upper[axis] = std::max(ring.upper[axis], point[axis]);
            }
        m_loops.push_back(std::move(ring));
    }
}

double LoopRefinement::factor(size_t index, const Vector3& point) const
{
    const Ring& ring = m_loops[index];
    for (size_t axis = 0; axis < 3; ++axis)
        if (point[axis] < ring.lower[axis] - ring.outer || point[axis] > ring.upper[axis] + ring.outer)
            return 1.0;
    double best = std::numeric_limits<double>::max();
    const size_t n = ring.points.size();
    for (size_t i = 0; i < n; ++i) {
        const Vector3& a = ring.points[i];
        const Vector3& b = ring.points[(i + 1) % n];
        const Vector3 candidate = a + (b - a) * closestRatioOnSegment(point, a, b);
        best = std::min(best, (candidate - point).lengthSquared());
    }
    const double d = std::sqrt(best);
    if (d >= ring.outer)
        return 1.0;
    const double x = clamp01((d - ring.inner) / (ring.outer - ring.inner));
    const double blend = x * x * (3.0 - 2.0 * x);
    return std::exp((1.0 - blend) * std::log(ring.factor));
}

// ---------------------------------------------------------------------------------------------------------------
// The working mesh of one island, as the guides see it

namespace {

    struct IslandMesh {
        const std::vector<std::vector<size_t>>* triangles = nullptr;
        std::vector<std::vector<uint32_t>> vertexNeighbors; // ascending
        std::vector<std::vector<uint32_t>> vertexFaces; // ascending
        std::vector<size_t> faceNeighbors; // 3 per face: the face across the edge from corner k to k + 1, or none
        std::vector<std::vector<uint32_t>> featureNeighbors; // per vertex: the other ends of its boundary and sharp edges
        std::vector<char> boundaryVertex;
        std::vector<double> vertexEdge; // mean length of the edges at a vertex

        void build(const std::vector<Vector3>& vertices, const std::vector<std::vector<size_t>>& faces, double sharpEdgeDegrees)
        {
            triangles = &faces;
            const size_t vertexCount = vertices.size(), faceCount = faces.size();
            vertexNeighbors.assign(vertexCount, std::vector<uint32_t>());
            vertexFaces.assign(vertexCount, std::vector<uint32_t>());
            featureNeighbors.assign(vertexCount, std::vector<uint32_t>());
            boundaryVertex.assign(vertexCount, 0);
            faceNeighbors.assign(3 * faceCount, none);
            struct Half {
                uint64_t key;
                uint32_t face, local;
            };
            std::vector<Half> halves;
            halves.reserve(3 * faceCount);
            for (size_t f = 0; f < faceCount; ++f)
                for (size_t k = 0; k < 3; ++k) {
                    const size_t a = faces[f][k], b = faces[f][(k + 1) % 3];
                    halves.push_back({ EdgeSet::key(a, b), (uint32_t)f, (uint32_t)k });
                    vertexFaces[a].push_back((uint32_t)f);
                }
            std::sort(halves.begin(), halves.end(), [](const Half& x, const Half& y) {
                return x.key < y.key || (x.key == y.key && (x.face < y.face || (x.face == y.face && x.local < y.local)));
            });
            const double sharpCosine = std::cos(std::min(180.0, std::max(0.0, sharpEdgeDegrees)) * M_PI / 180.0);
            for (size_t i = 0; i < halves.size();) {
                size_t j = i + 1;
                while (j < halves.size() && halves[j].key == halves[i].key)
                    ++j;
                const uint32_t a = (uint32_t)(halves[i].key >> 32), b = (uint32_t)(halves[i].key & 0xffffffffu);
                vertexNeighbors[a].push_back(b);
                vertexNeighbors[b].push_back(a);
                bool feature = 2 != j - i;
                if (2 == j - i) {
                    faceNeighbors[3 * halves[i].face + halves[i].local] = halves[i + 1].face;
                    faceNeighbors[3 * halves[i + 1].face + halves[i + 1].local] = halves[i].face;
                    const auto& first = faces[halves[i].face];
                    const auto& second = faces[halves[i + 1].face];
                    const Vector3 n0 = Vector3::normal(vertices[first[0]], vertices[first[1]], vertices[first[2]]);
                    const Vector3 n1 = Vector3::normal(vertices[second[0]], vertices[second[1]], vertices[second[2]]);
                    feature = sharpEdgeDegrees < 180.0 && Vector3::dotProduct(n0, n1) <= sharpCosine;
                } else {
                    boundaryVertex[a] = boundaryVertex[b] = 1;
                }
                if (feature) {
                    featureNeighbors[a].push_back(b);
                    featureNeighbors[b].push_back(a);
                }
                i = j;
            }
            vertexEdge.assign(vertexCount, 0.0);
            for (size_t v = 0; v < vertexCount; ++v) {
                std::sort(vertexNeighbors[v].begin(), vertexNeighbors[v].end());
                std::sort(featureNeighbors[v].begin(), featureNeighbors[v].end());
                double sum = 0.0;
                for (uint32_t u : vertexNeighbors[v])
                    sum += (vertices[u] - vertices[v]).length();
                vertexEdge[v] = vertexNeighbors[v].empty() ? 0.0 : sum / (double)vertexNeighbors[v].size();
            }
        }

        bool adjacent(size_t a, size_t b) const
        {
            return std::binary_search(vertexNeighbors[a].begin(), vertexNeighbors[a].end(), (uint32_t)b);
        }
    };

    Vector3 faceNormalOf(const std::vector<Vector3>& vertices, const std::vector<size_t>& triangle)
    {
        return Vector3::normal(vertices[triangle[0]], vertices[triangle[1]], vertices[triangle[2]]);
    }

    // -----------------------------------------------------------------------------------------------------------
    // Flow: what direction each face near a stroke should take

    struct FlowAccumulator {
        std::vector<double> x, y, influence;
        std::vector<uint32_t> stamp;
        uint32_t current = 0;
    };

    void projectStroke(const IslandMesh& mesh, const std::vector<Vector3>& vertices, const TriangleTree& tree,
        const GuideStroke& stroke, double h, FlowAccumulator* accumulator)
    {
        std::vector<Vector3> points = stroke.points, normals;
        if (stroke.normals.size() == stroke.points.size())
            normals = stroke.normals;
        const bool hasNormals = !normals.empty();
        StrokeFilter::apply(&points, hasNormals ? &normals : nullptr, stroke.closed, h, StrokeFilter::strongRounds, StrokeFilter::strongPasses);
        StrokeFilter::resample(&points, hasNormals ? &normals : nullptr, stroke.closed, h / 2.0);
        const size_t n = points.size();
        if (n < 2)
            return;
        const bool closed = stroke.closed && n >= 3;
        const double radius = stroke.radius;
        const auto& triangles = *mesh.triangles;

        // Seeds: the nearest accepted face of every sample, which also tells the side of the surface.
        std::vector<Vector3> sampleNormal(n);
        std::vector<size_t> seed(n, none);
        const double reach = std::max(radius, 2.0 * h);
        for (size_t i = 0; i < n; ++i) {
            const Vector3 normal = hasNormals ? normals[i] : Vector3();
            const bool known = normal.lengthSquared() > 1e-12;
            const TriangleTree::Hit hit = tree.nearest(points[i], reach, [&](size_t face) {
                return !known || Vector3::dotProduct(tree.normal(face), normal) >= 0.0;
            });
            if (none == hit.face)
                continue;
            seed[i] = hit.face;
            sampleNormal[i] = known ? normal.normalized() : tree.normal(hit.face);
        }

        const size_t segments = closed ? n : n - 1;
        double length = 0.0;
        for (size_t i = 0; i < segments; ++i)
            length += (points[(i + 1) % n] - points[i]).length();
        const double spacing = length / (double)segments;
        if (!(spacing > 0.0))
            return;
        // Samples within twice the radius along the stroke of the sample the neighbouring face belonged to.
        const size_t window = (size_t)std::ceil(2.0 * radius / spacing) + 2;
        const bool scanAll = 2 * window + 1 >= n;

        const uint32_t id = ++accumulator->current;
        std::vector<std::pair<size_t, size_t>> queue; // face, sample to start the search from
        for (size_t i = 0; i < n; ++i)
            if (none != seed[i] && accumulator->stamp[seed[i]] != id) {
                accumulator->stamp[seed[i]] = id;
                queue.push_back({ seed[i], i });
            }
        for (size_t head = 0; head < queue.size(); ++head) {
            const size_t face = queue[head].first, hint = queue[head].second;
            const auto& triangle = triangles[face];
            const Vector3 centroid = (vertices[triangle[0]] + vertices[triangle[1]] + vertices[triangle[2]]) / 3.0;
            size_t owner = hint;
            double best = std::numeric_limits<double>::max();
            const auto consider = [&](size_t j) {
                const double d = (points[j] - centroid).lengthSquared();
                if (d < best) {
                    best = d;
                    owner = j;
                }
            };
            if (scanAll) {
                for (size_t j = 0; j < n; ++j)
                    consider(j);
            } else {
                for (size_t k = 0; k <= 2 * window; ++k) {
                    const long offset = (long)k - (long)window;
                    long j = (long)hint + offset;
                    if (closed)
                        j = ((j % (long)n) + (long)n) % (long)n;
                    else if (j < 0 || j >= (long)n)
                        continue;
                    consider((size_t)j);
                }
            }
            // The exact distance to the two segments at that sample, and the tangent and normal there.
            double distanceSquared = std::numeric_limits<double>::max();
            Vector3 tangent, surfaceNormal;
            const auto segment = [&](size_t a, size_t b) {
                const double t = closestRatioOnSegment(centroid, points[a], points[b]);
                const Vector3 closest = points[a] + (points[b] - points[a]) * t;
                const double d = (closest - centroid).lengthSquared();
                if (d < distanceSquared) {
                    distanceSquared = d;
                    tangent = points[b] - points[a];
                    surfaceNormal = sampleNormal[a] * (1.0 - t) + sampleNormal[b] * t;
                }
            };
            if (closed || owner > 0)
                segment((owner + n - 1) % n, owner);
            if (closed || owner + 1 < n)
                segment(owner, (owner + 1) % n);
            if (distanceSquared >= radius * radius)
                continue;
            const Vector3 normal = faceNormalOf(vertices, triangle);
            if (surfaceNormal.lengthSquared() > 1e-12 && Vector3::dotProduct(normal, surfaceNormal) <= 0.0)
                continue; // the other side of a thin part, or round a sharp corner

            const double ratio = distanceSquared / (radius * radius);
            const double weight = std::min(1.0, stroke.strength) * (1.0 - ratio) * (1.0 - ratio);
            Vector3 inPlane = tangent - normal * Vector3::dotProduct(tangent, normal);
            const double tangentLength = tangent.length(), inPlaneLength = inPlane.length();
            if (tangentLength > 0.0 && inPlaneLength > 0.3 * tangentLength) {
                const Vector3 e1 = unitOr(vertices[triangle[1]] - vertices[triangle[0]], Vector3(1, 0, 0));
                const Vector3 e2 = Vector3::crossProduct(normal, e1);
                const double angle = 4.0 * std::atan2(Vector3::dotProduct(inPlane, e2), Vector3::dotProduct(inPlane, e1));
                accumulator->x[face] += weight * std::cos(angle);
                accumulator->y[face] += weight * std::sin(angle);
                accumulator->influence[face] = std::max(accumulator->influence[face], weight);
            }
            for (size_t k = 0; k < 3; ++k) {
                const size_t neighbor = mesh.faceNeighbors[3 * face + k];
                if (none != neighbor && accumulator->stamp[neighbor] != id) {
                    accumulator->stamp[neighbor] = id;
                    queue.push_back({ neighbor, owner });
                }
            }
        }
    }

    // -----------------------------------------------------------------------------------------------------------
    // Loop: a path of mesh edges along the stroke, with its vertices moved onto the stroke

    struct LoopPath {
        std::vector<size_t> vertices;
        std::vector<double> arc; // where on the curve each vertex belongs
        bool closed = false;
        GuideCurve curve;
    };

    struct BandVertex {
        size_t vertex;
        double distance, arc;
    };

    bool findLoopPath(const IslandMesh& mesh, const std::vector<Vector3>& vertices, const TriangleTree& tree,
        const std::vector<int>& pathOwner, LoopPath* path)
    {
        const GuideCurve& curve = path->curve;
        const double length = curve.length();
        const bool closed = curve.closed();
        const auto& triangles = *mesh.triangles;
        if (curve.empty() || !(length > 0.0))
            return false;

        // The band: vertices closer to the curve than 1.6 of their own edges.
        std::vector<BandVertex> band;
        std::unordered_map<size_t, uint32_t> bandIndex; // only looked up
        std::vector<size_t> queue;
        const auto visit = [&](size_t vertex) {
            if (bandIndex.end() != bandIndex.find(vertex))
                return;
            double arc = 0.0;
            const double distance = curve.closest(vertices[vertex], &arc);
            if (distance > 1.6 * mesh.vertexEdge[vertex]) {
                bandIndex.insert({ vertex, 0xffffffffu });
                return;
            }
            bandIndex.insert({ vertex, (uint32_t)band.size() });
            band.push_back({ vertex, distance, arc });
            queue.push_back(vertex);
        };
        for (const Vector3& point : curve.points()) {
            const TriangleTree::Hit hit = tree.nearest(point);
            if (none == hit.face)
                continue;
            // Seeds are taken whatever their distance: a triangle under the curve belongs to the band.
            for (size_t k = 0; k < 3; ++k) {
                const size_t vertex = triangles[hit.face][k];
                if (bandIndex.end() != bandIndex.find(vertex))
                    continue;
                double arc = 0.0;
                const double distance = curve.closest(vertices[vertex], &arc);
                bandIndex.insert({ vertex, (uint32_t)band.size() });
                band.push_back({ vertex, distance, arc });
                queue.push_back(vertex);
            }
        }
        for (size_t head = 0; head < queue.size(); ++head)
            for (uint32_t neighbor : mesh.vertexNeighbors[queue[head]])
                visit(neighbor);
        if (band.size() < 3)
            return false;
        const auto indexOf = [&](size_t vertex) {
            const auto found = bandIndex.find(vertex);
            return bandIndex.end() == found ? 0xffffffffu : found->second;
        };

        // Start and end. A closed curve starts at the band vertex nearest to it.
        uint32_t start = 0, finish = 0;
        if (closed) {
            for (uint32_t i = 1; i < band.size(); ++i)
                if (band[i].distance < band[start].distance || (band[i].distance == band[start].distance && band[i].vertex < band[start].vertex))
                    start = i;
        } else {
            const Vector3 ends[2] = { curve.pointAt(0.0), curve.pointAt(length) };
            uint32_t chosen[2] = { 0, 0 };
            for (int side = 0; side < 2; ++side) {
                double best = std::numeric_limits<double>::max();
                // An end within 0.6 edges of a boundary takes a boundary vertex.
                double bestBoundary = std::numeric_limits<double>::max();
                uint32_t boundaryChoice = 0xffffffffu;
                for (uint32_t i = 0; i < band.size(); ++i) {
                    const size_t v = band[i].vertex;
                    const double d = (vertices[v] - ends[side]).length();
                    if (d < best || (d == best && v < band[chosen[side]].vertex)) {
                        best = d;
                        chosen[side] = i;
                    }
                    if (!mesh.boundaryVertex[v])
                        continue;
                    for (uint32_t u : mesh.featureNeighbors[v]) {
                        if (!mesh.boundaryVertex[u])
                            continue;
                        const double t = closestRatioOnSegment(ends[side], vertices[v], vertices[u]);
                        const double toEdge = (vertices[v] + (vertices[u] - vertices[v]) * t - ends[side]).length();
                        if (toEdge <= 0.6 * mesh.vertexEdge[v] && d < bestBoundary) {
                            bestBoundary = d;
                            boundaryChoice = i;
                        }
                    }
                }
                if (0xffffffffu != boundaryChoice)
                    chosen[side] = boundaryChoice;
            }
            start = chosen[0];
            finish = chosen[1];
            if (start == finish)
                return false;
        }

        // Shortest path that never runs back along the curve.
        const double startArc = closed ? band[start].arc : 0.0;
        const auto unrolled = [&](uint32_t i) {
            if (!closed)
                return band[i].arc;
            double u = band[i].arc - startArc;
            if (u < 0.0)
                u += length;
            return i == start ? 0.0 : u;
        };
        std::vector<double> cost(band.size(), std::numeric_limits<double>::max());
        std::vector<uint32_t> previous(band.size(), 0xffffffffu);
        typedef std::pair<double, uint32_t> Entry;
        std::priority_queue<Entry, std::vector<Entry>, std::greater<Entry>> open;
        cost[start] = 0.0;
        open.push({ 0.0, start });
        const auto edgeCost = [&](uint32_t a, uint32_t b) {
            const size_t va = band[a].vertex, vb = band[b].vertex;
            const double edge = (vertices[va] - vertices[vb]).length();
            const double local = 0.5 * (mesh.vertexEdge[va] + mesh.vertexEdge[vb]);
            double factor = 1.0 + 4.0 * 0.5 * (band[a].distance * band[a].distance + band[b].distance * band[b].distance) / (local * local);
            // Another loop already runs here: cross it where needed, but do not follow it.
            if (pathOwner[va] >= 0 || pathOwner[vb] >= 0)
                factor *= 8.0;
            return edge * factor;
        };
        double bestClosing = std::numeric_limits<double>::max();
        uint32_t closingVertex = 0xffffffffu;
        while (!open.empty()) {
            const Entry entry = open.top();
            open.pop();
            const uint32_t a = entry.second;
            if (entry.first > cost[a])
                continue;
            if (!closed && a == finish)
                break;
            if (closed && entry.first >= bestClosing)
                break;
            const double ua = unrolled(a);
            for (uint32_t neighbor : mesh.vertexNeighbors[band[a].vertex]) {
                const uint32_t b = indexOf(neighbor);
                if (0xffffffffu == b)
                    continue;
                const double edge = (vertices[band[a].vertex] - vertices[neighbor]).length();
                if (closed && b == start) {
                    // Closing the ring: only from the far half.
                    if (ua > 0.5 * length && a != start) {
                        const double total = cost[a] + edgeCost(a, b);
                        if (total < bestClosing) {
                            bestClosing = total;
                            closingVertex = a;
                        }
                    }
                    continue;
                }
                const double step = unrolled(b) - ua;
                if (step < -0.25 * edge || (closed && step > 0.5 * length))
                    continue;
                const double total = cost[a] + edgeCost(a, b);
                if (total < cost[b]) {
                    cost[b] = total;
                    previous[b] = a;
                    open.push({ total, b });
                }
            }
        }
        uint32_t last = closed ? closingVertex : finish;
        if (0xffffffffu == last || cost[last] == std::numeric_limits<double>::max())
            return false;
        std::vector<uint32_t> chain;
        for (uint32_t i = last; 0xffffffffu != i; i = previous[i]) {
            chain.push_back(i);
            if (chain.size() > band.size())
                return false;
        }
        std::reverse(chain.begin(), chain.end());
        if (chain.front() != start)
            return false;

        // Drop a vertex whose two path neighbours share an edge: the three would end on one line.
        bool changed = true;
        while (changed) {
            changed = false;
            const size_t count = chain.size();
            if (count <= (closed ? 4u : 2u))
                break;
            for (size_t i = closed ? 0 : 1; i < (closed ? count : count - 1); ++i) {
                const size_t before = band[chain[(i + count - 1) % count]].vertex, after = band[chain[(i + 1) % count]].vertex;
                if (mesh.adjacent(before, after)) {
                    chain.erase(chain.begin() + (long)i);
                    changed = true;
                    break;
                }
            }
        }
        if (chain.size() < (closed ? 4u : 2u))
            return false;

        path->closed = closed;
        path->vertices.clear();
        path->arc.clear();
        for (uint32_t i : chain) {
            path->vertices.push_back(band[i].vertex);
            path->arc.push_back(closed ? startArc + unrolled(i) : band[i].arc);
        }
        if (!closed) {
            path->arc.front() = 0.0;
            path->arc.back() = length;
        }
        return true;
    }

    // Where the path vertices go on the curve: in order, not closer together than a part of an edge.
    bool spreadAlongCurve(const IslandMesh& mesh, LoopPath* path)
    {
        const size_t n = path->vertices.size();
        const double length = path->curve.length();
        std::vector<double>& arc = path->arc;
        const double first = arc[0];
        for (double& value : arc)
            value -= first; // a closed path now runs from 0 to less than the length
        std::vector<double> gap(n, 0.0);
        for (size_t i = 0; i < n; ++i)
            gap[i] = 0.3 * std::min(mesh.vertexEdge[path->vertices[i]], mesh.vertexEdge[path->vertices[(i + 1) % n]]);
        const double end = path->closed ? length : arc[n - 1];
        // Two rounds of evening out, then the order is made strict.
        for (int round = 0; round < 2; ++round) {
            std::vector<double> next = arc;
            for (size_t i = 1; i + 1 < n; ++i)
                next[i] = 0.5 * arc[i] + 0.25 * (arc[i - 1] + arc[i + 1]);
            if (path->closed && n >= 3)
                next[n - 1] = 0.5 * arc[n - 1] + 0.25 * (arc[n - 2] + length);
            arc.swap(next);
        }
        for (size_t i = 1; i < n; ++i)
            arc[i] = std::max(arc[i], arc[i - 1] + gap[i - 1]);
        const double limit = path->closed ? end - gap[n - 1] : end;
        if (arc[n - 1] > limit) {
            arc[n - 1] = limit;
            for (size_t i = n - 1; i-- > 1;)
                arc[i] = std::min(arc[i], arc[i + 1] - gap[i]);
            if (n > 1 && arc[1] < arc[0] + 0.5 * gap[0])
                return false; // more vertices than the curve has room for
        }
        for (double& value : arc)
            value += first;
        return true;
    }

    // A vertex on a boundary or a sharp edge moves only along it.
    Vector3 alongFeature(const IslandMesh& mesh, const std::vector<Vector3>& pristine, size_t vertex, const Vector3& wanted)
    {
        const auto& ends = mesh.featureNeighbors[vertex];
        if (ends.empty())
            return wanted;
        if (2 != ends.size())
            return pristine[vertex]; // a corner or the end of a crease stays
        Vector3 best = pristine[vertex];
        double bestDistance = (best - wanted).lengthSquared();
        for (uint32_t other : ends) {
            const double t = closestRatioOnSegment(wanted, pristine[vertex], pristine[other]);
            // Not past the middle of the edge: the next vertex has its own share.
            const Vector3 candidate = pristine[vertex] + (pristine[other] - pristine[vertex]) * std::min(0.45, t);
            const double d = (candidate - wanted).lengthSquared();
            if (d < bestDistance) {
                bestDistance = d;
                best = candidate;
            }
        }
        return best;
    }

    bool trianglesValid(const std::vector<Vector3>& vertices, const std::vector<Vector3>& pristine,
        const std::vector<std::vector<size_t>>& triangles, const std::vector<uint32_t>& faces)
    {
        for (uint32_t face : faces) {
            const auto& t = triangles[face];
            const Vector3 before = Vector3::crossProduct(pristine[t[1]] - pristine[t[0]], pristine[t[2]] - pristine[t[0]]);
            const Vector3 after = Vector3::crossProduct(vertices[t[1]] - vertices[t[0]], vertices[t[2]] - vertices[t[0]]);
            const double beforeLength = before.length(), afterLength = after.length();
            // Not turned over, and not squeezed to a sliver of what it was.
            if (Vector3::dotProduct(before, after) <= 0.3 * beforeLength * afterLength || afterLength < 0.02 * beforeLength)
                return false;
        }
        return true;
    }

}

// Least squares on the distance of the curve's samples from the polyline, with a small price on bending. Edges
// cannot follow a wobble that is shorter than they are; drawn through its middle they lie on more of the stroke
// than from crest to crest, and the directions that a loop locks in the field are steadier.
void fitPolylineToCurve(const GuideCurve& curve, bool closed, const std::vector<double>& arcs, const std::vector<char>& fixed,
    const std::vector<double>& limit, std::vector<Vector3>* targets)
{
    const size_t n = targets->size();
    const double length = curve.length();
    if (n < (closed ? 5u : 3u) || !(length > 0.0) || arcs.size() != n || fixed.size() != n || limit.size() != n)
        return;
    const size_t segments = closed ? n : n - 1;
    const double span = closed ? length : arcs[n - 1] - arcs[0];
    if (!(span > 0.0))
        return;
    const size_t perSegment = 8;
    const size_t sampleCount = segments * perSegment;
    const auto wrapped = [&](double arc) {
        if (!closed)
            return arc;
        arc = std::fmod(arc, length);
        return arc < 0.0 ? arc + length : arc;
    };
    std::vector<Vector3> samples(sampleCount);
    std::vector<double> sampleArc(sampleCount);
    for (size_t j = 0; j < sampleCount; ++j) {
        sampleArc[j] = arcs[0] + span * ((double)j + 0.5) / (double)sampleCount;
        samples[j] = curve.pointAt(wrapped(sampleArc[j]));
    }
    const std::vector<Vector3> onCurve = *targets;
    // The price on bending, for each sample. Measured on 24 hand-drawn loops (noise of 0.27 quad edges, sphere and
    // blob at 2000 to 8000 quads), mean coverage: 0.831 with none, 0.839 with 0.02, 0.843 with 0.05, 0.837 with 0.1,
    // 0.825 with 0.2, 0.808 with 0.5; small rings keep their size up to 0.1. Smoothing the stroke once more before
    // the fit (0.825 to 0.830) and weights that let go of the far samples (0.839) were measured too, and dropped.
    const double bending = 0.05 * (double)perSegment;
    const auto at = [&](size_t i, long offset) { // the index of a neighbour along the path, or n when there is none
        const long k = (long)i + offset;
        if (closed)
            return (size_t)(((k % (long)n) + (long)n) % (long)n);
        return k < 0 || k >= (long)n ? n : (size_t)k;
    };
    for (int round = 0; round < 4; ++round) {
        std::vector<Vector3>& p = *targets;
        // Normal equations, five entries a row: the neighbours at -2 .. +2 along the polyline.
        std::vector<double> matrix(5 * n, 0.0);
        std::vector<Vector3> right(n);
        const auto add = [&](size_t i, size_t k, double value) {
            long offset = (long)k - (long)i;
            if (closed) {
                if (offset > (long)n / 2)
                    offset -= (long)n;
                if (offset < -(long)n / 2)
                    offset += (long)n;
            }
            matrix[5 * i + (size_t)(offset + 2)] += value;
        };
        size_t interval = 0;
        for (size_t j = 0; j < sampleCount; ++j) {
            while (interval + 1 < segments && sampleArc[j] >= (interval + 1 < n ? arcs[interval + 1] : arcs[0] + length))
                ++interval;
            double best = std::numeric_limits<double>::max(), bestRatio = 0.0;
            size_t bestSegment = interval;
            for (long offset = -1; offset <= 1; ++offset) {
                long k = (long)interval + offset;
                if (closed)
                    k = ((k % (long)segments) + (long)segments) % (long)segments;
                else if (k < 0 || k >= (long)segments)
                    continue;
                const Vector3& a = p[(size_t)k];
                const Vector3& b = p[((size_t)k + 1) % n];
                const double t = closestRatioOnSegment(samples[j], a, b);
                const double d = (a + (b - a) * t - samples[j]).lengthSquared();
                if (d < best) {
                    best = d;
                    bestRatio = t;
                    bestSegment = (size_t)k;
                }
            }
            const size_t a = bestSegment, b = (bestSegment + 1) % n;
            const double wa = 1.0 - bestRatio, wb = bestRatio;
            add(a, a, wa * wa);
            add(a, b, wa * wb);
            add(b, a, wa * wb);
            add(b, b, wb * wb);
            right[a] += samples[j] * wa;
            right[b] += samples[j] * wb;
        }
        for (size_t i = 0; i < n; ++i) {
            const size_t before = at(i, -1), after = at(i, 1);
            if (n == before || n == after)
                continue;
            const size_t index[3] = { before, i, after };
            const double coefficient[3] = { 1.0, -2.0, 1.0 };
            for (int x = 0; x < 3; ++x)
                for (int y = 0; y < 3; ++y)
                    add(index[x], index[y], bending * coefficient[x] * coefficient[y]);
        }
        for (size_t i = 0; i < n; ++i)
            matrix[5 * i + 2] += 1e-9;
        // Conjugate gradients over the free targets; the fixed ones stay as they are.
        const auto apply = [&](const std::vector<Vector3>& x, std::vector<Vector3>* result) {
            for (size_t i = 0; i < n; ++i) {
                Vector3 sum;
                if (!fixed[i])
                    for (long offset = -2; offset <= 2; ++offset) {
                        const size_t k = at(i, offset);
                        if (n != k)
                            sum += x[k] * matrix[5 * i + (size_t)(offset + 2)];
                    }
                (*result)[i] = sum;
            }
        };
        std::vector<Vector3> x = p, residual(n), direction(n), product(n);
        apply(x, &product);
        double rr = 0.0;
        for (size_t i = 0; i < n; ++i) {
            residual[i] = fixed[i] ? Vector3() : right[i] - product[i];
            rr += residual[i].lengthSquared();
        }
        direction = residual;
        const double stop = 1e-24 * std::max(1e-300, rr);
        for (size_t step = 0; step < 4 * n + 20 && rr > stop; ++step) {
            apply(direction, &product); // the fixed entries of `direction` are zero
            double curvature = 0.0;
            for (size_t i = 0; i < n; ++i)
                curvature += Vector3::dotProduct(direction[i], product[i]);
            if (!(curvature > 0.0))
                break;
            const double alpha = rr / curvature;
            double next = 0.0;
            for (size_t i = 0; i < n; ++i) {
                x[i] = x[i] + direction[i] * alpha;
                residual[i] = residual[i] - product[i] * alpha;
                next += residual[i].lengthSquared();
            }
            const double beta = next / rr;
            rr = next;
            for (size_t i = 0; i < n; ++i)
                direction[i] = residual[i] + direction[i] * beta;
        }
        for (size_t i = 0; i < n; ++i) {
            if (fixed[i])
                continue;
            Vector3 offset = x[i] - onCurve[i];
            const double distance = offset.length();
            if (!(distance == distance))
                offset = Vector3(); // not a number: stay on the curve
            else if (distance > limit[i])
                offset *= limit[i] / distance;
            p[i] = onCurve[i] + offset;
        }
    }
}

namespace {

    // RetoPro (review round two; the organic core's change 17, engine/UPSTREAM.md, on this core's data): the rims
    // of the working mesh as a Loop stroke sees them. Points every quarter of an edge on the mean line of each
    // boundary over one and a half edges to either side, with the direction of that stretch and the distance at
    // which a stroke is still on the rim: half an edge, and what the boundary itself leaves of its mean line on
    // top, up to one edge more. On an even rim that is the rim. On a jagged one (faces deleted from a mesh: an eye
    // socket cut into a sculpt) the single boundary edges point up to 60 degrees away from the outline and lie up
    // to half a triangle beside it; a ring on the outline got a path that ran on the rim in places and on the next
    // row of vertices between them, and squashed the faces there [icosphere of 20480 triangles without a cap, ring
    // on the outline, Organic values, 5000 quads: a rim of 79 edges for 54 without the stroke].
    struct RimSamples {
        std::vector<Vector3> points, directions;
        std::vector<double> reach;
        bool empty() const { return points.empty(); }
    };

    void smoothRims(const IslandMesh& mesh, const std::vector<Vector3>& vertices, double h, RimSamples* rims)
    {
        const auto& triangles = *mesh.triangles;
        std::vector<std::pair<size_t, size_t>> edges; // the boundary edges: one face has them
        for (size_t v = 0; v < vertices.size(); ++v) {
            if (!mesh.boundaryVertex[v])
                continue;
            for (uint32_t u : mesh.featureNeighbors[v]) {
                if (u <= v || !mesh.boundaryVertex[u])
                    continue;
                size_t shared = 0;
                for (uint32_t face : mesh.vertexFaces[v]) {
                    const auto& t = triangles[face];
                    if (t[0] == u || t[1] == u || t[2] == u)
                        ++shared;
                }
                if (1 == shared)
                    edges.push_back({ v, (size_t)u });
            }
        }
        if (edges.empty())
            return;
        std::unordered_map<size_t, std::vector<size_t>> edgesAt; // only looked up
        for (size_t i = 0; i < edges.size(); ++i) {
            edgesAt[edges[i].first].push_back(i);
            edgesAt[edges[i].second].push_back(i);
        }
        std::vector<char> taken(edges.size(), 0);
        const double step = 0.25 * h, served = 0.5 * h, reachLimit = 1.5 * h, smooth = 1.5 * h;
        for (size_t first = 0; first < edges.size(); ++first) {
            if (taken[first])
                continue;
            // One boundary, in the order of its edges; a vertex where two boundaries touch has more ways on, and
            // the first one that is free is taken.
            std::vector<size_t> chain = { edges[first].first, edges[first].second };
            taken[first] = 1;
            for (int side = 0; side < 2; ++side) {
                for (;;) {
                    const size_t end = chain.back();
                    if (chain.size() > 2 && end == chain.front())
                        break;
                    size_t next = none;
                    for (size_t candidate : edgesAt[end])
                        if (!taken[candidate]) {
                            next = candidate;
                            break;
                        }
                    if (none == next)
                        break;
                    taken[next] = 1;
                    chain.push_back(edges[next].first == end ? edges[next].second : edges[next].first);
                }
                if (chain.size() > 2 && chain.back() == chain.front())
                    break;
                std::reverse(chain.begin(), chain.end());
            }
            const bool closed = chain.size() > 3 && chain.front() == chain.back();
            std::vector<Vector3> line;
            line.reserve(chain.size());
            for (size_t vertex : chain)
                line.push_back(vertices[vertex]);
            std::vector<double> along(line.size(), 0.0);
            for (size_t i = 1; i < line.size(); ++i)
                along[i] = along[i - 1] + (line[i] - line[i - 1]).length();
            const double total = along.back();
            if (!(total > 0.0))
                continue;
            const auto at = [&](double s) {
                if (closed) {
                    s = std::fmod(s, total);
                    if (s < 0.0)
                        s += total;
                } else {
                    s = std::min(total, std::max(0.0, s));
                }
                const size_t upper = (size_t)(std::upper_bound(along.begin(), along.end(), s) - along.begin());
                const size_t i = std::min(line.size() - 1, std::max<size_t>(1, upper));
                const double length = along[i] - along[i - 1];
                const double t = length > 0.0 ? std::min(1.0, std::max(0.0, (s - along[i - 1]) / length)) : 0.0;
                return line[i - 1] + (line[i] - line[i - 1]) * t;
            };
            const double window = std::min(smooth, 0.25 * total);
            const size_t samples = std::max<size_t>(1, (size_t)std::ceil(total / step));
            for (size_t k = 0; k < samples; ++k) {
                const double s = total * ((double)k + 0.5) / (double)samples;
                Vector3 mean, spread[9];
                for (int j = 0; j < 9; ++j) {
                    spread[j] = at(s + window * ((double)j - 4.0) / 4.0);
                    mean += spread[j];
                }
                mean /= 9.0;
                Vector3 direction = spread[8] - spread[0];
                if (!(direction.length() > 1e-9 * h))
                    direction = at(s + 0.5 * step) - at(s - 0.5 * step);
                if (!(direction.length() > 0.0))
                    continue;
                direction = direction.normalized();
                double rough = 0.0;
                for (int j = 0; j < 9; ++j) {
                    const Vector3 offset = spread[j] - mean;
                    rough = std::max(rough, (offset - direction * Vector3::dotProduct(offset, direction)).length());
                }
                rims->points.push_back(mean);
                rims->directions.push_back(direction);
                rims->reach.push_back(std::min(reachLimit, served + rough));
            }
        }
    }

    // The samples of a Loop stroke that a rim serves: within the reach of a point of the smoothed rim and along it
    // (within 30 degrees). The rim is a line of the quad mesh already, so such a part gets no path of its own
    // (unservedLoopParts) and no direction rows (prepareIslandGuides).
    std::vector<char> rimServed(const std::vector<Vector3>& points, bool closed, const RimSamples& rims)
    {
        const size_t n = points.size();
        std::vector<char> served(n, 0);
        if (rims.empty() || n < 2)
            return served;
        closed = closed && n >= 3;
        const double aligned = std::cos(30.0 * M_PI / 180.0);
        for (size_t i = 0; i < n; ++i) {
            const size_t before = closed ? (i + n - 1) % n : (i > 0 ? i - 1 : 0);
            const size_t after = closed ? (i + 1) % n : std::min(i + 1, n - 1);
            const Vector3 tangent = unitOr(points[after] - points[before], Vector3());
            for (size_t k = 0; k < rims.points.size(); ++k)
                if ((rims.points[k] - points[i]).lengthSquared() < rims.reach[k] * rims.reach[k]
                    && std::fabs(Vector3::dotProduct(rims.directions[k], tangent)) > aligned) {
                    served[i] = 1;
                    break;
                }
        }
        return served;
    }

    // RetoPro: the parts of a Loop stroke that no earlier loop serves already. A sample is served when it lies within
    // three quarters of an edge of the curve of a loop that has its path, and runs along it (within 30 degrees).
    // The same ring drawn twice, or a second ring a fraction of an edge beside the first, used to get a path of its
    // own on the next row of vertices, and that row was then moved onto the same curve: squashed and folded faces
    // between the two paths, triangles and poles all along the ring [open tube, 4000 quads: 17 folded faces, 52
    // triangles and 144 poles; one ring: none]. The earlier path is a line of the quad mesh already, so the stroke
    // is followed there without a path of its own. A stretch shorter than two edges does not count (the stroke only
    // crosses or touches the other loop), and what is left between two served stretches gets a path when it is at
    // least four edges long. The same figures as the organic core has (GuideConstants::loopServed...).
    // `onRim` (may be null): the samples that a rim serves already (rimServed); they are served like those along an
    // earlier loop. `servedOut` (may be null) gets what counts as served in the end, sample by sample.
    void unservedLoopParts(const std::vector<Vector3>& points, bool closed, const std::vector<LoopPath>& paths, double h,
        std::vector<std::pair<std::vector<Vector3>, bool>>* parts, const std::vector<char>* onRim = nullptr,
        std::vector<char>* servedOut = nullptr)
    {
        const size_t n = points.size();
        parts->clear();
        closed = closed && n >= 3;
        if (nullptr != servedOut)
            servedOut->assign(n, 0);
        if (nullptr != onRim && onRim->size() != n)
            onRim = nullptr;
        if ((paths.empty() && nullptr == onRim) || n < 2) {
            parts->push_back({ points, closed });
            return;
        }
        const double reach = 0.75 * h, aligned = std::cos(30.0 * M_PI / 180.0), leastServed = 2.0 * h, leastRun = 4.0 * h;
        std::vector<char> served(n, 0);
        for (size_t i = 0; i < n; ++i) {
            if (nullptr != onRim && (*onRim)[i]) {
                served[i] = 1;
                continue;
            }
            const size_t before = closed ? (i + n - 1) % n : (i > 0 ? i - 1 : 0);
            const size_t after = closed ? (i + 1) % n : std::min(i + 1, n - 1);
            const Vector3 tangent = unitOr(points[after] - points[before], Vector3());
            for (const LoopPath& path : paths) {
                double arc = 0.0;
                if (path.curve.closest(points[i], &arc) < reach
                    && std::fabs(Vector3::dotProduct(path.curve.tangentAt(arc), tangent)) > aligned) {
                    served[i] = 1;
                    break;
                }
            }
        }
        // Stretches of served and of other samples, round a closed curve from a place where the two meet.
        struct Run {
            size_t first, count;
            bool served;
        };
        const auto runsOf = [&]() {
            std::vector<Run> runs;
            size_t start = 0;
            if (closed) {
                start = n;
                for (size_t i = 0; i < n && n == start; ++i)
                    if (served[i] != served[(i + n - 1) % n])
                        start = i;
                if (n == start) {
                    runs.push_back({ 0, n, 0 != served[0] });
                    return runs;
                }
            }
            for (size_t k = 0; k < n;) {
                size_t count = 1;
                const char flag = served[(start + k) % n];
                while (k + count < n && served[(start + k + count) % n] == flag)
                    ++count;
                runs.push_back({ (start + k) % n, count, 0 != flag });
                k += count;
            }
            return runs;
        };
        const auto lengthOf = [&](const Run& run) {
            double length = 0.0;
            for (size_t k = 0; k + 1 < run.count; ++k)
                length += (points[(run.first + k + 1) % n] - points[(run.first + k) % n]).length();
            return length;
        };
        std::vector<Run> runs = runsOf();
        bool changed = false;
        for (const Run& run : runs)
            if (run.served && run.count < n && lengthOf(run) < leastServed) {
                for (size_t k = 0; k < run.count; ++k)
                    served[(run.first + k) % n] = 0;
                changed = true;
            }
        if (changed)
            runs = runsOf();
        if (nullptr != servedOut)
            *servedOut = served;
        if (1 == runs.size()) {
            if (!runs[0].served)
                parts->push_back({ points, closed });
            return;
        }
        for (const Run& run : runs) {
            if (run.served || lengthOf(run) < leastRun)
                continue;
            std::vector<Vector3> part;
            part.reserve(run.count);
            for (size_t k = 0; k < run.count; ++k)
                part.push_back(points[(run.first + k) % n]);
            parts->push_back({ std::move(part), false });
        }
    }

}

void prepareIslandGuides(const std::vector<Vector3>& vertices, const std::vector<std::vector<size_t>>& triangles,
    const std::vector<GuideStroke>& strokes, double h, double sharpEdgeDegrees, IslandGuides* guides)
{
    *guides = IslandGuides();
    if (strokes.empty() || vertices.empty() || triangles.empty() || !(h > 0.0))
        return;
    IslandMesh mesh;
    mesh.build(vertices, triangles, sharpEdgeDegrees);
    TriangleTree tree;
    tree.build(vertices, triangles);

    // Loops first: they move vertices, and the directions are taken from the mesh as it will be solved.
    std::vector<Vector3> embedded = vertices;
    std::vector<int> pathOwner(vertices.size(), -1);
    std::vector<LoopPath> paths;
    // The rims, made when the first Loop stroke asks for them, and for every stroke that a rim serves in part or as
    // a whole the pieces that still give direction rows (see smoothRims and rimServed).
    RimSamples rims;
    bool rimsMade = false;
    std::vector<char> rowsReplaced(strokes.size(), 0);
    std::vector<std::vector<GuideStroke>> rowPieces(strokes.size());
    for (const GuideStroke& stroke : strokes) {
        if (GuideStroke::Loop != stroke.kind)
            continue;
        ++guides->loopsAsked;
        if (!rimsMade) {
            smoothRims(mesh, vertices, h, &rims);
            rimsMade = true;
        }
        std::vector<Vector3> points = stroke.points, normals;
        if (stroke.normals.size() == stroke.points.size())
            normals = stroke.normals;
        const bool hasNormals = !normals.empty();
        StrokeFilter::apply(&points, hasNormals ? &normals : nullptr, stroke.closed, h, StrokeFilter::lightRounds, StrokeFilter::lightPasses);
        // The filtered points have left the surface a little; the curve to lie on is their projection.
        for (size_t i = 0; i < points.size(); ++i) {
            const Vector3 normal = hasNormals ? normals[i] : Vector3();
            const bool known = normal.lengthSquared() > 1e-12;
            const TriangleTree::Hit hit = tree.nearest(points[i], std::max(stroke.radius, 2.0 * h), [&](size_t face) {
                return !known || Vector3::dotProduct(tree.normal(face), normal) >= 0.0;
            });
            if (none != hit.face)
                points[i] = hit.point;
        }
        // What an earlier loop serves already gets no path of its own (see unservedLoopParts).
        std::vector<std::pair<std::vector<Vector3>, bool>> parts;
        const std::vector<char> onRim = rimServed(points, stroke.closed, rims);
        bool anyOnRim = false;
        for (char flag : onRim)
            anyOnRim = anyOnRim || 0 != flag;
        std::vector<char> servedSamples;
        unservedLoopParts(points, stroke.closed, paths, h, &parts, anyOnRim ? &onRim : nullptr, &servedSamples);
        if (anyOnRim) {
            // Direction rows only for the stretches that no rim serves; along the rim they worked against the
            // rim's own edges. Without any sample on a rim the stroke gives its rows as a whole, as before.
            const size_t n = points.size();
            const size_t strokeIndex = (size_t)(&stroke - strokes.data());
            std::vector<char> free(n, 0);
            bool anyFree = false;
            for (size_t i = 0; i < n; ++i) {
                free[i] = onRim[i] && i < servedSamples.size() && servedSamples[i];
                anyFree = anyFree || 0 != free[i];
            }
            if (anyFree) {
                rowsReplaced[strokeIndex] = 1;
                const bool ring = stroke.closed && n >= 3;
                size_t start = 0;
                if (ring)
                    for (size_t i = 0; i < n; ++i)
                        if (free[i] && !free[(i + 1) % n]) {
                            start = (i + 1) % n;
                            break;
                        }
                for (size_t k = 0; k < n;) {
                    if (free[(start + k) % n]) {
                        ++k;
                        continue;
                    }
                    GuideStroke piece;
                    piece.kind = stroke.kind;
                    piece.closed = false;
                    piece.strength = stroke.strength;
                    piece.radius = stroke.radius;
                    piece.sizeMultiplier = stroke.sizeMultiplier;
                    double length = 0.0;
                    for (; k < n && !free[(start + k) % n]; ++k) {
                        const size_t index = (start + k) % n;
                        if (!piece.points.empty())
                            length += (points[index] - piece.points.back()).length();
                        piece.points.push_back(points[index]);
                        if (hasNormals)
                            piece.normals.push_back(normals[index]);
                    }
                    if (piece.points.size() >= 2 && length >= 2.0 * h)
                        rowPieces[strokeIndex].push_back(std::move(piece));
                }
            }
        }
        if (parts.empty())
            ++guides->loopsEmbedded;
        for (const auto& part : parts) {
            LoopPath path;
            path.curve = GuideCurve(part.first, part.second);
            if (!findLoopPath(mesh, vertices, tree, pathOwner, &path))
                continue;
            const size_t n = path.vertices.size();
            // Three vertices of one triangle on the same loop would be squeezed onto one line.
            bool usable = true;
            {
                std::vector<char> onPath(0);
                std::unordered_map<size_t, char> mark; // only looked up
                for (size_t vertex : path.vertices)
                    if (!mark.insert({ vertex, 1 }).second)
                        usable = false; // the path meets itself
                for (size_t i = 0; i < n && usable; ++i)
                    for (uint32_t face : mesh.vertexFaces[path.vertices[i]]) {
                        const auto& t = triangles[face];
                        if (mark.end() != mark.find(t[0]) && mark.end() != mark.find(t[1]) && mark.end() != mark.find(t[2])) {
                            usable = false;
                            break;
                        }
                    }
            }
            if (!usable || !spreadAlongCurve(mesh, &path))
                continue;

            // Targets on the curve. A vertex that an earlier loop holds goes to where the two curves meet.
            std::vector<Vector3> targets(n);
            for (size_t i = 0; i < n; ++i) {
                const size_t vertex = path.vertices[i];
                Vector3 target = path.curve.pointAt(path.arc[i]);
                if (pathOwner[vertex] >= 0) {
                    const GuideCurve& other = paths[(size_t)pathOwner[vertex]].curve;
                    Vector3 meeting = embedded[vertex];
                    for (int round = 0; round < 6; ++round) {
                        path.curve.closest(meeting, nullptr, &meeting);
                        other.closest(meeting, nullptr, &meeting);
                    }
                    target = meeting;
                }
                targets[i] = alongFeature(mesh, vertices, vertex, target);
            }
            // The path as a whole is laid where it fits the stroke best: its vertices leave the curve by a part of
            // an edge, so that the edges between them do not cut every bend of the stroke short.
            {
                std::vector<char> fixed(n, 0);
                std::vector<double> limit(n, 0.0);
                for (size_t i = 0; i < n; ++i) {
                    const size_t vertex = path.vertices[i];
                    fixed[i] = pathOwner[vertex] >= 0 || !mesh.featureNeighbors[vertex].empty() || (!path.closed && (0 == i || i + 1 == n));
                    limit[i] = 0.35 * mesh.vertexEdge[vertex];
                }
                fitPolylineToCurve(path.curve, path.closed, path.arc, fixed, limit, &targets);
                // Back onto the surface.
                for (size_t i = 0; i < n; ++i) {
                    if (fixed[i])
                        continue;
                    const TriangleTree::Hit hit = tree.nearest(targets[i], 2.0 * mesh.vertexEdge[path.vertices[i]]);
                    if (none != hit.face)
                        targets[i] = hit.point;
                }
            }

            // The faces and the loose vertices that the move can disturb: two rings around the path.
            std::vector<uint32_t> loose, touchedFaces;
            {
                std::unordered_map<size_t, int> ring; // only looked up
                std::vector<size_t> frontier = path.vertices;
                for (size_t vertex : frontier)
                    ring.insert({ vertex, 0 });
                for (int level = 1; level <= 2; ++level) {
                    std::vector<size_t> next;
                    for (size_t vertex : frontier)
                        for (uint32_t neighbor : mesh.vertexNeighbors[vertex])
                            if (ring.insert({ neighbor, level }).second) {
                                next.push_back(neighbor);
                                if (pathOwner[neighbor] < 0 && mesh.featureNeighbors[neighbor].empty())
                                    loose.push_back(neighbor);
                            }
                    frontier.swap(next);
                }
                std::sort(loose.begin(), loose.end());
                for (const auto& item : ring)
                    for (uint32_t face : mesh.vertexFaces[item.first])
                        touchedFaces.push_back(face);
                std::sort(touchedFaces.begin(), touchedFaces.end());
                touchedFaces.erase(std::unique(touchedFaces.begin(), touchedFaces.end()), touchedFaces.end());
            }

            // Move, relax the two rings, and check. A move that folds a triangle is tried again at a shorter length.
            const std::vector<Vector3> before = embedded;
            bool done = false;
            for (double amount : { 1.0, 0.75, 0.5, 0.25 }) {
                embedded = before;
                for (size_t i = 0; i < n; ++i)
                    embedded[path.vertices[i]] = before[path.vertices[i]] + (targets[i] - before[path.vertices[i]]) * amount;
                std::vector<Vector3> moved(loose.size());
                for (int iteration = 0; iteration < 6; ++iteration) {
                    for (size_t k = 0; k < loose.size(); ++k) {
                        const size_t vertex = loose[k];
                        Vector3 center;
                        for (uint32_t neighbor : mesh.vertexNeighbors[vertex])
                            center += embedded[neighbor];
                        center /= (double)mesh.vertexNeighbors[vertex].size();
                        Vector3 position = embedded[vertex] + (center - embedded[vertex]) * 0.5;
                        const TriangleTree::Hit hit = tree.nearest(position, 2.0 * mesh.vertexEdge[vertex]);
                        moved[k] = none != hit.face ? hit.point : embedded[vertex];
                    }
                    for (size_t k = 0; k < loose.size(); ++k)
                        embedded[loose[k]] = moved[k];
                }
                if (trianglesValid(embedded, vertices, triangles, touchedFaces)) {
                    done = true;
                    break;
                }
            }
            if (!done) {
                embedded = before;
                continue;
            }
            const int index = (int)paths.size();
            for (size_t vertex : path.vertices)
                if (pathOwner[vertex] < 0)
                    pathOwner[vertex] = index;
            paths.push_back(std::move(path));
            ++guides->loopsEmbedded;
        }
    }
    for (const LoopPath& path : paths) {
        HeldCurve curve;
        curve.closed = path.closed;
        curve.loop = true;
        const size_t n = path.vertices.size();
        for (size_t i = 0; i < n; ++i) {
            curve.points.push_back(embedded[path.vertices[i]]);
            if (i + 1 < n || path.closed)
                guides->loopEdges.insert(path.vertices[i], path.vertices[(i + 1) % n]);
        }
        guides->loopCurves.push_back(std::move(curve));
    }
    guides->loopEdges.finalize();
    if (!paths.empty())
        guides->vertices = embedded;

    // Directions, on the mesh as it is now.
    FlowAccumulator accumulator;
    accumulator.x.assign(triangles.size(), 0.0);
    accumulator.y.assign(triangles.size(), 0.0);
    accumulator.influence.assign(triangles.size(), 0.0);
    accumulator.stamp.assign(triangles.size(), 0);
    TriangleTree embeddedTree;
    if (!paths.empty())
        embeddedTree.build(embedded, triangles);
    for (size_t index = 0; index < strokes.size(); ++index) {
        const GuideStroke& stroke = strokes[index];
        if (GuideStroke::Density == stroke.kind)
            continue;
        if (!rowsReplaced[index]) {
            projectStroke(mesh, embedded, paths.empty() ? tree : embeddedTree, stroke, h, &accumulator);
            continue;
        }
        for (const GuideStroke& piece : rowPieces[index])
            projectStroke(mesh, embedded, paths.empty() ? tree : embeddedTree, piece, h, &accumulator);
    }
    bool anyDirection = false;
    for (size_t face = 0; face < triangles.size() && !anyDirection; ++face)
        anyDirection = accumulator.influence[face] > 0.0;
    if (!anyDirection)
        return;
    guides->faces.direction.assign(triangles.size(), Vector3());
    guides->faces.coherence.assign(triangles.size(), 0.0);
    guides->faces.influence = accumulator.influence;
    for (size_t face = 0; face < triangles.size(); ++face) {
        const double coherence = std::hypot(accumulator.x[face], accumulator.y[face]);
        if (coherence <= 1e-9)
            continue;
        const auto& triangle = triangles[face];
        const Vector3 normal = faceNormalOf(embedded, triangle);
        const Vector3 e1 = unitOr(embedded[triangle[1]] - embedded[triangle[0]], Vector3(1, 0, 0));
        const Vector3 e2 = Vector3::crossProduct(normal, e1);
        const double angle = std::atan2(accumulator.y[face], accumulator.x[face]) / 4.0;
        guides->faces.direction[face] = e1 * std::cos(angle) + e2 * std::sin(angle);
        guides->faces.coherence[face] = coherence;
    }
}

// ---------------------------------------------------------------------------------------------------------------
// Sharp edges as curves

void collectFeatureCurves(const std::vector<Vector3>& vertices, const std::vector<std::vector<size_t>>& triangles,
    double sharpEdgeDegrees, std::vector<HeldCurve>* curves)
{
    if (vertices.empty() || triangles.empty() || sharpEdgeDegrees >= 180.0)
        return;
    IslandMesh mesh;
    mesh.build(vertices, triangles, sharpEdgeDegrees);
    // Sharp edges only: the vertices of a boundary do not move at all.
    std::vector<std::vector<uint32_t>> sharp(vertices.size());
    bool any = false;
    for (size_t v = 0; v < vertices.size(); ++v)
        for (uint32_t u : mesh.featureNeighbors[v]) {
            bool boundaryEdge = false;
            if (mesh.boundaryVertex[v] && mesh.boundaryVertex[u]) {
                // An edge between two boundary vertices is a boundary edge when only one face has it.
                size_t shared = 0;
                for (uint32_t face : mesh.vertexFaces[v]) {
                    const auto& t = triangles[face];
                    if (t[0] == u || t[1] == u || t[2] == u)
                        ++shared;
                }
                boundaryEdge = shared < 2;
            }
            if (!boundaryEdge) {
                sharp[v].push_back(u);
                any = true;
            }
        }
    if (!any)
        return;
    const size_t minimumPoints = 5;
    std::vector<std::vector<char>> taken(vertices.size());
    for (size_t v = 0; v < vertices.size(); ++v)
        taken[v].assign(sharp[v].size(), 0);
    const auto take = [&](size_t a, size_t b) {
        for (size_t k = 0; k < sharp[a].size(); ++k)
            if (sharp[a][k] == b)
                taken[a][k] = 1;
        for (size_t k = 0; k < sharp[b].size(); ++k)
            if (sharp[b][k] == a)
                taken[b][k] = 1;
    };
    // A corner of the part: three or more sharp edges meet. Not when more than three of ten edges are sharp: that
    // is a rough surface, where three sharp edges meet in most vertices (the blob at a sharp angle of 5 degrees has
    // four of ten; the parts of tests/stress/hard_surface.py 4 to 19 of a hundred).
    size_t sharpEnds = 0, edgeEnds = 0;
    for (size_t v = 0; v < vertices.size(); ++v) {
        sharpEnds += sharp[v].size();
        edgeEnds += mesh.vertexNeighbors[v].size();
    }
    const bool part = 10 * sharpEnds <= 3 * edgeEnds;
    const auto corner = [&](size_t v) {
        return part && sharp[v].size() >= 3;
    };
    // A short chain between two corners is held only when it is at least one and a half average edges of this
    // working mesh long: an edge of the part that a quad can lie along. Shorter ones are the thickness of a thin
    // plate at its corners, or the steps of a terraced surface, far below the size of a quad; to hold them pins two
    // corners that the clean-up has to merge, and it tore the mesh there [fins of the stress corpus at 5000 quads,
    // 58 of its 70 short chains are that short: one new hole of 5 edges; the chains of a box two quads wide are 2
    // to 2.5 edges long].
    double edgeSum = 0.0;
    for (size_t v = 0; v < vertices.size(); ++v)
        for (uint32_t u : mesh.vertexNeighbors[v])
            edgeSum += (vertices[u] - vertices[v]).length();
    const double shortestHeld = edgeEnds > 0 ? 1.5 * edgeSum / (double)edgeEnds : 0.0;
    const auto walk = [&](size_t from, size_t slot) {
        HeldCurve curve;
        curve.points.push_back(vertices[from]);
        size_t previous = from, current = sharp[from][slot];
        take(previous, current);
        for (;;) {
            curve.points.push_back(vertices[current]);
            if (current == from) {
                curve.closed = true;
                curve.points.pop_back();
                break;
            }
            if (2 != sharp[current].size())
                break; // a corner, or the end of the crease
            const size_t next = sharp[current][0] == previous ? sharp[current][1] : sharp[current][0];
            if (next == previous)
                break;
            bool free = false;
            for (size_t k = 0; k < sharp[current].size(); ++k)
                if (sharp[current][k] == next && !taken[current][k])
                    free = true;
            if (!free)
                break;
            take(current, next);
            previous = current;
            current = next;
        }
        // A crease is a chain of some length. Two or three sharp edges in a row are noise of the surface, and to
        // hold vertices there only stands in the way of the clean-up. A short chain between two corners of the part
        // (see `corner` above) is the edge of a small part, a key or the head of a bolt: every chain of a box about
        // two quads wide is that short, and without them the box had no held edge at all and lost its eight corners.
        bool betweenCorners = !curve.closed && curve.points.size() < minimumPoints && corner(from) && corner(current);
        if (betweenCorners) {
            double length = 0.0;
            for (size_t i = 0; i + 1 < curve.points.size(); ++i)
                length += (curve.points[i + 1] - curve.points[i]).length();
            betweenCorners = length >= shortestHeld;
        }
        if (curve.points.size() >= minimumPoints || betweenCorners)
            curves->push_back(std::move(curve));
    };
    // Chains that start at a corner or at an end, then the rings that have neither.
    for (size_t v = 0; v < vertices.size(); ++v)
        if (!sharp[v].empty() && 2 != sharp[v].size())
            for (size_t k = 0; k < sharp[v].size(); ++k)
                if (!taken[v][k])
                    walk(v, k);
    for (size_t v = 0; v < vertices.size(); ++v)
        for (size_t k = 0; k < sharp[v].size(); ++k)
            if (!taken[v][k])
                walk(v, k);
}

// ---------------------------------------------------------------------------------------------------------------
// Segments in a grid

void SegmentGrid::build(const std::vector<HeldCurve>& curves, double cellSize, double margin)
{
    m_segments.clear();
    m_curves.clear();
    m_loop.clear();
    m_cells.clear();
    m_cellSize = cellSize > 0.0 ? cellSize : 1.0;
    m_margin = margin > 0.0 ? margin : 0.0;
    for (size_t index = 0; index < curves.size(); ++index) {
        m_curves.push_back(GuideCurve(curves[index].points, curves[index].closed));
        m_loop.push_back(curves[index].loop ? 1 : 0);
        const GuideCurve& curve = m_curves.back();
        const auto& points = curve.points();
        for (size_t i = 0; i < curve.segmentCount(); ++i) {
            Segment segment;
            segment.a = points[i];
            segment.b = points[(i + 1) % points.size()];
            segment.curve = (int)index;
            segment.arc = curve.arcOfPoint(i);
            const uint32_t id = (uint32_t)m_segments.size();
            m_segments.push_back(segment);
            // Every cell that the box of the segment touches, grown by the margin: a lookup then needs one cell.
            long lower[3], upper[3];
            for (size_t axis = 0; axis < 3; ++axis) {
                lower[axis] = (long)std::floor((std::min(segment.a[axis], segment.b[axis]) - m_margin) / m_cellSize);
                upper[axis] = (long)std::floor((std::max(segment.a[axis], segment.b[axis]) + m_margin) / m_cellSize);
            }
            for (long x = lower[0]; x <= upper[0]; ++x)
                for (long y = lower[1]; y <= upper[1]; ++y)
                    for (long z = lower[2]; z <= upper[2]; ++z)
                        m_cells[cellKey(x, y, z)].push_back(id);
        }
    }
}

int SegmentGrid::curveAt(const Vector3& point, double tolerance, double* arc, Vector3* closest) const
{
    if (m_segments.empty())
        return -1;
    const auto found = m_cells.find(cellKey((long)std::floor(point[0] / m_cellSize),
        (long)std::floor(point[1] / m_cellSize), (long)std::floor(point[2] / m_cellSize)));
    if (m_cells.end() == found)
        return -1;
    int best = -1;
    double bestDistance = tolerance * tolerance, bestArc = 0.0;
    Vector3 bestPoint = point;
    bool second = false;
    for (uint32_t id : found->second) {
        const Segment& segment = m_segments[id];
        const double t = closestRatioOnSegment(point, segment.a, segment.b);
        const Vector3 candidate = segment.a + (segment.b - segment.a) * t;
        const double d = (candidate - point).lengthSquared();
        if (d > tolerance * tolerance)
            continue;
        if (best >= 0 && segment.curve != best)
            second = true;
        if (best < 0 || d < bestDistance) {
            best = segment.curve;
            bestDistance = d;
            bestArc = segment.arc + (segment.b - segment.a).length() * t;
            bestPoint = candidate;
        }
    }
    if (second)
        return -2;
    if (nullptr != arc)
        *arc = bestArc;
    if (nullptr != closest)
        *closest = bestPoint;
    return best;
}

bool SegmentGrid::closestPoint(const Vector3& point, double reach, Vector3* closest, double* distance) const
{
    if (m_segments.empty())
        return false;
    const auto found = m_cells.find(cellKey((long)std::floor(point[0] / m_cellSize),
        (long)std::floor(point[1] / m_cellSize), (long)std::floor(point[2] / m_cellSize)));
    if (m_cells.end() == found)
        return false;
    bool any = false;
    double bestDistance = reach * reach;
    Vector3 bestPoint = point;
    for (uint32_t id : found->second) {
        const Segment& segment = m_segments[id];
        const double t = closestRatioOnSegment(point, segment.a, segment.b);
        const Vector3 candidate = segment.a + (segment.b - segment.a) * t;
        const double d = (candidate - point).lengthSquared();
        if (d > reach * reach || (any && !(d < bestDistance)))
            continue;
        any = true;
        bestDistance = d;
        bestPoint = candidate;
    }
    if (!any)
        return false;
    if (nullptr != closest)
        *closest = bestPoint;
    if (nullptr != distance)
        *distance = std::sqrt(bestDistance);
    return true;
}

}

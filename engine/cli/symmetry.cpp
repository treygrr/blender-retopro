// SPDX-License-Identifier: MIT
#include "symmetry.h"
#include "strokes.h"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <unordered_map>

namespace symmetry {

namespace {

constexpr uint32_t kNone = 0xFFFFFFFFu;
constexpr size_t kLoopProbes = 256; // points per piece of the cut that are looked for in the result
constexpr double kCutLoopEdge = 0.25; // working-mesh edges: a loop with an edge this near the plane is on the cut
constexpr double kSnapReach = 0.5; // working-mesh edges: vertices of such a loop this near are moved onto the plane
constexpr double kOpeningReach = 1.5; // working-mesh edges between a leftover boundary edge and an opening of the input
constexpr double kCornerReach = 1.0; // working-mesh edges: a rim vertex this near a corner of the half is moved into it
constexpr double kNearPlane = 0.1; // of a vertex's shortest edge: nearer to the plane than this, it is moved onto it
constexpr double kCornerTaken = 0.5; // working-mesh edges: a plane vertex this near a corner is the corner's vertex
constexpr double kCornerShortest = 0.2; // working-mesh edges: no move into a corner may leave an edge shorter than this
constexpr double kOneSidedPatch = 0.01; // of the input area: a patch without a mirror image makes the source asymmetric

struct EdgeUse {
    uint32_t low, high;
    bool operator<(const EdgeUse& other) const { return low != other.low ? low < other.low : high < other.high; }
    bool operator==(const EdgeUse& other) const { return low == other.low && high == other.high; }
};

// Edges with exactly one face, sorted; `crowded` gets those with more than two.
template <class Faces>
std::vector<EdgeUse> boundaryEdges(const Faces& faces, std::vector<EdgeUse>* crowded = nullptr)
{
    std::vector<EdgeUse> edges;
    for (const auto& face : faces) {
        const size_t corners = face.size();
        for (size_t k = 0; k < corners; ++k) {
            const uint32_t a = (uint32_t)face[k], b = (uint32_t)face[(k + 1) % corners];
            if (a != b)
                edges.push_back({ std::min(a, b), std::max(a, b) });
        }
    }
    std::sort(edges.begin(), edges.end());
    std::vector<EdgeUse> boundary;
    for (size_t begin = 0, end = 0; begin < edges.size(); begin = end) {
        for (end = begin + 1; end < edges.size() && edges[end] == edges[begin]; ++end) { }
        if (1 == end - begin)
            boundary.push_back(edges[begin]);
        else if (end - begin > 2 && nullptr != crowded)
            crowded->push_back(edges[begin]);
    }
    return boundary;
}

double distanceToSegment(const Vec3& p, const Vec3& a, const Vec3& b)
{
    const Vec3 ab = b - a;
    const double size = squaredLength(ab);
    const double t = size > 0.0 ? std::min(1.0, std::max(0.0, dot(p - a, ab) / size)) : 0.0;
    return distance(p, a + ab * t);
}

// Distance from `p` to the nearest of the segments, given as pairs of end points; infinite when there is none.
double distanceToSegments(const Vec3& p, const std::vector<Vec3>& ends)
{
    double best = INFINITY;
    for (size_t i = 0; i + 1 < ends.size(); i += 2)
        best = std::min(best, distanceToSegment(p, ends[i], ends[i + 1]));
    return best;
}

// The length of the shortest edge at every vertex; infinite at a vertex without a triangle.
std::vector<double> shortestEdges(const std::vector<Vec3>& vertices, const std::vector<Tri>& triangles)
{
    std::vector<double> shortest(vertices.size(), INFINITY);
    for (const Tri& tri : triangles) {
        for (size_t k = 0; k < 3; ++k) {
            const uint32_t a = tri[k], b = tri[(k + 1) % 3];
            const double length = distance(vertices[a], vertices[b]);
            shortest[a] = std::min(shortest[a], length);
            shortest[b] = std::min(shortest[b], length);
        }
    }
    return shortest;
}

}

// --- the input ---------------------------------------------------------------------------------------------------------

HalfMesh cutMesh(const TriMesh& mesh, const Plane& plane, double snap)
{
    HalfMesh out;
    std::vector<Vec3>& vertices = out.mesh.vertices;
    vertices = mesh.vertices;
    // A vertex that is much nearer to the plane than to its neighbours would leave cut edges of almost no length,
    // and the core keeps boundary vertices where they are. So such a vertex is moved onto the plane as well.
    const std::vector<double> shortest = shortestEdges(vertices, mesh.triangles);
    std::vector<double> side(vertices.size());
    for (size_t v = 0; v < vertices.size(); ++v) {
        side[v] = plane.side(vertices[v]);
        if (std::abs(side[v]) < std::max(snap, kNearPlane * shortest[v]) && std::isfinite(shortest[v])) {
            vertices[v] = plane.project(vertices[v]);
            side[v] = 0.0;
        }
    }
    // A new vertex where an edge crosses the plane, shared by the faces on both sides of the edge. The map is only
    // asked for single keys; the vertices are numbered in the order of the triangles.
    std::unordered_map<uint64_t, uint32_t> cuts;
    const auto cutVertex = [&](uint32_t i, uint32_t j) {
        const uint32_t low = std::min(i, j), high = std::max(i, j);
        const auto found = cuts.find((uint64_t)low << 32 | high);
        if (found != cuts.end())
            return found->second;
        const double t = side[low] / (side[low] - side[high]);
        const uint32_t index = (uint32_t)vertices.size();
        vertices.push_back(plane.project(lerp(vertices[low], vertices[high], t)));
        side.push_back(0.0);
        cuts.emplace((uint64_t)low << 32 | high, index);
        return index;
    };
    out.mesh.triangles.reserve(mesh.triangles.size() / 2 + 16);
    for (const Tri& tri : mesh.triangles) {
        size_t above = 0, below = 0;
        for (uint32_t corner : tri) {
            above += side[corner] > 0.0 ? 1 : 0;
            below += side[corner] < 0.0 ? 1 : 0;
        }
        if (0 == above)
            continue; // on the other side, or lying in the plane
        if (0 == below) {
            out.mesh.triangles.push_back(tri);
            continue;
        }
        uint32_t polygon[4];
        size_t corners = 0;
        for (size_t k = 0; k < 3; ++k) {
            const uint32_t i = tri[k], j = tri[(k + 1) % 3];
            if (side[i] >= 0.0)
                polygon[corners++] = i;
            if (side[i] * side[j] < 0.0)
                polygon[corners++] = cutVertex(i, j);
        }
        if (3 == corners) {
            out.mesh.triangles.push_back({ polygon[0], polygon[1], polygon[2] });
        } else if (4 == corners) {
            // The shorter diagonal gives the better pair of triangles.
            if (distance(vertices[polygon[0]], vertices[polygon[2]]) <= distance(vertices[polygon[1]], vertices[polygon[3]])) {
                out.mesh.triangles.push_back({ polygon[0], polygon[1], polygon[2] });
                out.mesh.triangles.push_back({ polygon[0], polygon[2], polygon[3] });
            } else {
                out.mesh.triangles.push_back({ polygon[0], polygon[1], polygon[3] });
                out.mesh.triangles.push_back({ polygon[1], polygon[2], polygon[3] });
            }
        }
    }

    // The cut: edges with one face whose two ends lie on the plane.
    std::vector<EdgeUse> onPlane;
    for (const EdgeUse& edge : boundaryEdges(out.mesh.triangles)) {
        if (0.0 == side[edge.low] && 0.0 == side[edge.high])
            onPlane.push_back(edge);
    }
    DisjointSets pieces(vertices.size());
    for (const EdgeUse& edge : onPlane)
        pieces.join(edge.low, edge.high);
    std::vector<uint32_t> loopOfRoot(vertices.size(), kNone);
    for (const EdgeUse& edge : onPlane) {
        const uint32_t root = pieces.find(edge.low);
        if (kNone == loopOfRoot[root]) {
            loopOfRoot[root] = (uint32_t)out.cutLoops.size();
            out.cutLoops.emplace_back();
        }
        out.cutLoops[loopOfRoot[root]].push_back((vertices[edge.low] + vertices[edge.high]) * 0.5);
    }
    for (auto& loop : out.cutLoops) {
        if (loop.size() <= kLoopProbes)
            continue;
        std::vector<Vec3> fewer(kLoopProbes);
        for (size_t i = 0; i < kLoopProbes; ++i)
            fewer[i] = loop[i * loop.size() / kLoopProbes];
        loop.swap(fewer);
    }
    compactVertices(&out.mesh);
    return out;
}

std::vector<Vec3> openingsAtPlane(const CleanedMesh& mesh, const Plane& plane, double reach, double snap)
{
    // An edge that cutMesh() moves into the plane is part of the cut, whatever it was in the input: its mirror image
    // closes it. Were it listed here, a hole in the half beside it would pass for the opening (a half model whose
    // open rim lies in the plane).
    const std::vector<double> shortest = shortestEdges(mesh.vertices, mesh.triangles);
    const auto inPlane = [&](uint32_t v, double side) {
        return std::abs(side) < std::max(snap, kNearPlane * shortest[v]) && std::isfinite(shortest[v]);
    };
    std::vector<Vec3> ends;
    for (const EdgeUse& edge : boundaryEdges(mesh.triangles)) {
        const Vec3 &a = mesh.vertices[edge.low], &b = mesh.vertices[edge.high];
        const double sideA = plane.side(a), sideB = plane.side(b);
        if (inPlane(edge.low, sideA) && inPlane(edge.high, sideB))
            continue;
        if (std::abs(sideA) < reach || std::abs(sideB) < reach || sideA * sideB < 0.0) {
            ends.push_back(a);
            ends.push_back(b);
        }
    }
    return ends;
}

bool openingCrossesPlane(const CleanedMesh& mesh, const Plane& plane, double snap)
{
    for (const EdgeUse& edge : boundaryEdges(mesh.triangles)) {
        const double sideA = plane.side(mesh.vertices[edge.low]), sideB = plane.side(mesh.vertices[edge.high]);
        if (std::abs(sideA) < snap || std::abs(sideB) < snap || sideA * sideB < 0.0)
            return true;
    }
    return false;
}

// --- strokes -----------------------------------------------------------------------------------------------------------

StrokeSide cutStroke(const GuideRecord& record, const Plane& plane, double quadEdge, std::vector<StrokePiece>* pieces)
{
    pieces->clear();
    const size_t count = record.points.size();
    std::vector<double> side(count);
    bool allNear = true, anyKept = false, anyOther = false;
    for (size_t i = 0; i < count; ++i) {
        side[i] = plane.side(record.points[i]);
        allNear = allNear && std::abs(side[i]) <= quadEdge;
        anyKept = anyKept || side[i] >= 0.0;
        anyOther = anyOther || side[i] < 0.0;
    }
    StrokePiece whole;
    whole.points = record.points;
    whole.normals = record.normals;
    whole.closed = record.closed;
    if (StrokeDensity != record.type && allNear) {
        pieces->push_back(std::move(whole));
        return StrokeSide::CentreLine;
    }
    if (!anyOther) {
        pieces->push_back(std::move(whole));
        return StrokeSide::Kept;
    }
    if (!anyKept)
        return StrokeSide::OtherSide;

    // Walk along the stroke and collect the runs on the kept side.
    std::vector<StrokePiece> runs;
    StrokePiece current;
    bool open = false, entersAtStart = false;
    Vec3 startPoint, startNormal;
    const size_t segments = record.closed ? count : count - 1;
    for (size_t i = 0; i < count; ++i) {
        if (side[i] >= 0.0) {
            current.points.push_back(record.points[i]);
            current.normals.push_back(record.normals[i]);
            open = true;
        }
        if (i >= segments)
            break;
        const size_t j = (i + 1) % count;
        if (side[i] * side[j] < 0.0) {
            const double t = side[i] / (side[i] - side[j]);
            const Vec3 point = plane.project(lerp(record.points[i], record.points[j], t));
            const Vec3 normal = unit(lerp(record.normals[i], record.normals[j], t));
            if (side[i] > 0.0) { // leaves the kept side
                current.points.push_back(point);
                current.normals.push_back(normal);
                runs.push_back(std::move(current));
                current = StrokePiece();
                open = false;
            } else if (0 == j) { // a closed stroke comes back just before its first point
                entersAtStart = true;
                startPoint = point;
                startNormal = normal;
            } else {
                current.points.push_back(point);
                current.normals.push_back(normal);
                open = true;
            }
        } else if (side[i] >= 0.0 && side[j] < 0.0) { // leaves through a point that lies on the plane
            runs.push_back(std::move(current));
            current = StrokePiece();
            open = false;
        }
    }
    if (open) {
        if (record.closed && !runs.empty() && side[0] >= 0.0) { // the last run goes on into the first one
            current.points.insert(current.points.end(), runs[0].points.begin(), runs[0].points.end());
            current.normals.insert(current.normals.end(), runs[0].normals.begin(), runs[0].normals.end());
            runs[0] = std::move(current);
        } else {
            runs.push_back(std::move(current));
        }
    }
    if (entersAtStart && !runs.empty()) {
        runs[0].points.insert(runs[0].points.begin(), startPoint);
        runs[0].normals.insert(runs[0].normals.begin(), startNormal);
    }
    bool reaches = false; // more than a point lies on the kept side
    for (StrokePiece& run : runs) {
        const double length = run.points.size() < 2 ? 0.0 : strokes::length(run.points, false);
        if (!(length > 0.0))
            continue;
        reaches = true;
        // A density stroke is a painted area, so a short piece of one still counts.
        if (StrokeDensity != record.type && length < quadEdge)
            continue;
        pieces->push_back(std::move(run));
    }
    return !pieces->empty() ? StrokeSide::Cut : reaches ? StrokeSide::TooShort : StrokeSide::OtherSide;
}

// --- the result --------------------------------------------------------------------------------------------------------

JoinResult mirrorAndJoin(const JoinInput& input)
{
    JoinResult out;
    const Mesh& half = *input.half;
    const Plane& plane = input.plane;
    const double w = input.workingEdge;
    const size_t count = half.vertices.size();
    const std::vector<EdgeUse> boundary = boundaryEdges(half.faces);

    // Boundary loops on the cut: at least one edge of the loop lies within a quarter edge of the plane.
    std::vector<double> side(count);
    for (size_t v = 0; v < count; ++v)
        side[v] = plane.side(half.vertices[v]);
    DisjointSets loops(count);
    for (const EdgeUse& edge : boundary)
        loops.join(edge.low, edge.high);
    std::vector<char> onCut(count, 0), onBoundary(count, 0), snapped(count, 0);
    for (const EdgeUse& edge : boundary) {
        onBoundary[edge.low] = onBoundary[edge.high] = 1;
        if (std::abs(side[edge.low]) <= kCutLoopEdge * w && std::abs(side[edge.high]) <= kCutLoopEdge * w)
            onCut[loops.find(edge.low)] = 1;
    }
    std::vector<Vec3> vertices = half.vertices;
    for (uint32_t v = 0; v < count; ++v) {
        if (onBoundary[v] && onCut[loops.find(v)] && std::abs(side[v]) < kSnapReach * w) {
            snapped[v] = 1;
            vertices[v] = plane.project(vertices[v]);
        }
    }

    // Where an opening of the input crosses the plane, the boundary of the half has a corner: the cut on one side, the
    // rim of the opening on the other. The core does not always put a vertex there. The extraction can lose the last,
    // partial cell in the corner, and then the rim ends a part of an edge beside the plane and the boundary runs
    // from there straight down to the first vertex of the cut: the mirrored rim would have a notch at the plane. The
    // rim's last vertex is therefore moved into the corner, which is where the input's rim crosses the plane.
    {
        std::vector<Vec3> corners;
        const std::vector<Vec3>& ends = *input.openings;
        for (size_t i = 0; i + 1 < ends.size(); i += 2) {
            const double a = plane.side(ends[i]), b = plane.side(ends[i + 1]);
            if (a * b > 0.0 || (0.0 == a && 0.0 == b))
                continue;
            corners.push_back(plane.project(lerp(ends[i], ends[i + 1], a / (a - b))));
        }
        std::vector<uint32_t> cornerOf(count, kNone);
        if (!corners.empty()) {
            for (const EdgeUse& edge : boundary) {
                if (snapped[edge.low] == snapped[edge.high])
                    continue;
                const uint32_t v = snapped[edge.low] ? edge.high : edge.low; // the end of the rim
                double nearest = kCornerReach * w;
                for (size_t c = 0; c < corners.size(); ++c) {
                    const double d = distance(vertices[v], corners[c]);
                    if (d < nearest) {
                        nearest = d;
                        cornerOf[v] = (uint32_t)c;
                    }
                }
            }
            // A corner takes one vertex: of several rim vertices that want the same corner, the nearest.
            {
                std::vector<uint32_t> winner(corners.size(), kNone);
                for (uint32_t v = 0; v < count; ++v) {
                    const uint32_t c = cornerOf[v];
                    if (kNone == c)
                        continue;
                    if (kNone == winner[c] || distance(vertices[v], corners[c]) < distance(vertices[winner[c]], corners[c]))
                        winner[c] = v;
                }
                for (uint32_t v = 0; v < count; ++v) {
                    if (kNone != cornerOf[v] && winner[cornerOf[v]] != v)
                        cornerOf[v] = kNone;
                }
            }
            // Not when that would lay a whole face into the plane, and not when it would leave a sliver edge. The
            // usual sliver: the cut itself already ends beside the corner, so its last vertex is the corner's vertex.
            // That one slides along the plane into the corner, and the rim vertex stays where it is. [Sphere with
            // an opening across the plane, 500 to 1400 quads: the rim vertex was moved into a corner that the cut's
            // last vertex held already, which left an edge of 0.02 to 0.08 median edges on the symmetry line and a
            // quad with three corners on it; the `dirty` asset: an edge without length.]
            const auto placeOf = [&](size_t v) { return kNone != cornerOf[v] ? corners[cornerOf[v]] : vertices[v]; };
            std::vector<char> refused(count, 0);
            std::vector<std::pair<uint32_t, uint32_t>> slides; // plane vertex, corner
            for (const auto& face : half.faces) {
                const size_t n = face.size();
                const bool flat = std::all_of(face.begin(), face.end(), [&](size_t v) { return snapped[v] || kNone != cornerOf[v]; });
                for (size_t k = 0; k < n; ++k) {
                    const size_t v = face[k], next = face[(k + 1) % n];
                    if (flat)
                        refused[v] = 1;
                    if (v == next || (kNone == cornerOf[v] && kNone == cornerOf[next]) || !(distance(placeOf(v), placeOf(next)) < kCornerShortest * w))
                        continue;
                    refused[v] = refused[next] = 1;
                    for (int side = 0; side < 2; ++side) {
                        const size_t moved = 0 == side ? v : next, other = 0 == side ? next : v;
                        if (kNone != cornerOf[moved] && kNone == cornerOf[other] && snapped[other] && distance(vertices[other], corners[cornerOf[moved]]) < kCornerTaken * w)
                            slides.push_back({ (uint32_t)other, cornerOf[moved] });
                    }
                }
            }
            for (uint32_t v = 0; v < count; ++v) {
                if (refused[v])
                    cornerOf[v] = kNone;
            }
            for (const auto& slide : slides)
                vertices[slide.first] = corners[slide.second];
            for (uint32_t v = 0; v < count; ++v) {
                if (kNone == cornerOf[v])
                    continue;
                snapped[v] = 1;
                vertices[v] = corners[cornerOf[v]];
            }
        }
    }

    // The cut of the input must be open in the result: a core that fills it leaves two shells with a wall between.
    std::vector<Vec3> seam; // end points of the boundary edges that now lie on the plane
    for (const EdgeUse& edge : boundary) {
        if (snapped[edge.low] && snapped[edge.high]) {
            seam.push_back(vertices[edge.low]);
            seam.push_back(vertices[edge.high]);
        }
    }
    for (const std::vector<Vec3>& loop : *input.cutLoops) {
        size_t found = 0;
        for (const Vec3& point : loop)
            found += distanceToSegments(point, seam) <= w ? 1 : 0;
        if (4 * found < 3 * loop.size()) {
            out.reason = "the cut is not open in the result (" + std::to_string(found) + " of " + std::to_string(loop.size()) + " points found)";
            return out;
        }
    }

    // Mirror. Vertices on the plane are shared by both halves, so nothing has to be welded.
    std::vector<uint32_t> mirrored(count);
    out.mesh.vertices = vertices;
    for (uint32_t v = 0; v < count; ++v) {
        if (snapped[v]) {
            mirrored[v] = v;
        } else {
            mirrored[v] = (uint32_t)out.mesh.vertices.size();
            out.mesh.vertices.push_back(plane.mirror(vertices[v]));
        }
    }
    out.mesh.faces.reserve(2 * half.faces.size());
    for (int pass = 0; pass < 2; ++pass) {
        for (const auto& face : half.faces) {
            // A face that lies in the plane would meet its own mirror image.
            if (std::all_of(face.begin(), face.end(), [&](size_t v) { return 0 != snapped[v]; }))
                continue;
            if (0 == pass) {
                out.mesh.faces.push_back(face);
                continue;
            }
            std::vector<size_t> other(face.size());
            for (size_t k = 0; k < face.size(); ++k)
                other[k] = mirrored[face[face.size() - 1 - k]];
            out.mesh.faces.push_back(std::move(other));
        }
    }

    // Vertices on the plane keep their index, so an edge between two of them is where the halves meet.
    std::vector<EdgeUse> crowded;
    const std::vector<EdgeUse> left = boundaryEdges(out.mesh.faces, &crowded);
    for (const EdgeUse& edge : crowded) {
        if (edge.high < count && snapped[edge.low] && snapped[edge.high]) {
            out.reason = "an edge on the plane got more than two faces";
            return out;
        }
    }
    for (const EdgeUse& edge : left) {
        const Vec3 middle = (out.mesh.vertices[edge.low] + out.mesh.vertices[edge.high]) * 0.5;
        // "At the plane": near it, or with an end on it (a face is missing at the cut, and so is its mirror image).
        const bool touches = (edge.low < count && snapped[edge.low]) || (edge.high < count && snapped[edge.high]);
        if ((touches || std::abs(plane.side(middle)) < kSnapReach * w) && distanceToSegments(middle, *input.openings) > kOpeningReach * w) {
            char where[160];
            std::snprintf(where, sizeof where, " (at %.5g %.5g %.5g, %.2f working edges from an opening of the source, %s)", middle.x(), middle.y(), middle.z(),
                distanceToSegments(middle, *input.openings) / w, touches ? "an end on the plane" : "near the plane");
            out.reason = std::string("a boundary edge remains at the plane") + where;
            return out;
        }
    }
    out.accepted = true;
    return out;
}

double asymmetry(const std::vector<SurfaceSample>& samples, const Plane& plane, InputSurface* input, std::vector<double>* distances)
{
    if (nullptr != distances)
        distances->assign(samples.size(), 0.0);
    // The size of the model, not of the file: a stray triangle far away must not make an asymmetric model look
    // symmetric.
    const double size = input->mesh().keptDiagonal;
    if (samples.empty() || !(size > 0.0))
        return 0.0;
    // Samples on debris are left out, as debris is left out of the result: a loose bit far away that the engine
    // skipped would otherwise make a symmetric model look asymmetric, the more so the farther away it lies (its
    // distance is divided by the size of the model without it). Their distance stays 0, so oneSided() does not
    // count them as a patch without a mirror image either.
    const CleanedMesh& mesh = input->mesh();
    double sum = 0.0;
    size_t counted = 0;
    for (size_t i = 0; i < samples.size(); ++i) {
        if (mesh.islands[mesh.island[samples[i].triangle]].skipped)
            continue;
        const double d = input->closest(plane.mirror(samples[i].point)).distance;
        sum += d;
        ++counted;
        if (nullptr != distances)
            (*distances)[i] = d;
    }
    return 0 == counted ? 0.0 : sum / (double)counted / size;
}

bool oneSided(const std::vector<SurfaceSample>& samples, const std::vector<double>& distances, const Plane& plane, InputSurface* input, double reach)
{
    const CleanedMesh& mesh = input->mesh();
    if (samples.empty() || distances.size() != samples.size())
        return false;
    // A patch of the surface without a mirror image, as a lost patch of the coverage.
    std::vector<char> matched(samples.size(), 0);
    for (size_t i = 0; i < samples.size(); ++i)
        matched[i] = distances[i] <= reach ? 1 : 0;
    const std::vector<LostPatch> patches = findLostPatches(samples, matched, mesh.area);
    if (!patches.empty() && patches.front().areaRatio > kOneSidedPatch)
        return true;
    // A loose part without a counterpart may be far too small for that: an earring, a horn. Up to 16 of its
    // triangles are asked.
    if (mesh.islands.size() < 2)
        return false;
    const size_t probes = 16;
    std::vector<size_t> seen(mesh.islands.size(), 0), asked(mesh.islands.size(), 0), alone(mesh.islands.size(), 0);
    for (size_t t = 0; t < mesh.triangles.size(); ++t) {
        const uint32_t island = mesh.island[t];
        if (mesh.islands[island].skipped)
            continue;
        const size_t n = mesh.islands[island].triangles, k = seen[island]++;
        if ((k + 1) * probes / n == k * probes / n && n > probes)
            continue;
        const Tri& tri = mesh.triangles[t];
        const Vec3 middle = (mesh.vertices[tri[0]] + mesh.vertices[tri[1]] + mesh.vertices[tri[2]]) / 3.0;
        ++asked[island];
        alone[island] += input->closest(plane.mirror(middle), reach) ? 0 : 1;
    }
    for (size_t i = 0; i < mesh.islands.size(); ++i) {
        if (asked[i] > 0 && 2 * alone[i] > asked[i])
            return true;
    }
    return false;
}

}

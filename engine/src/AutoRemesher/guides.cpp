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
#include <AutoRemesher/Log>
#include <AutoRemesher/SurfaceMesh>
#include <algorithm>
#include <array>
#include <axisalignedboundingbox.h>
#include <axisalignedboundingboxtree.h>
#include <cmath>
#include <functional>
#include <limits>
#include <map>
#include <memory>
#include <queue>
#if defined(__APPLE__) || defined(emit)
#undef emit
#endif
#include <tbb/blocked_range.h>
#include <tbb/parallel_for.h>

namespace AutoRemesher {

namespace {

    const size_t npos = std::numeric_limits<size_t>::max();

    inline double dot(const Vector3& a, const Vector3& b)
    {
        return Vector3::dotProduct(a, b);
    }

    // Ericson, Real-Time Collision Detection, 5.1.5.
    Vector3 closestOnTriangle(const Vector3& p, const Vector3& a, const Vector3& b, const Vector3& c)
    {
        const Vector3 ab = b - a, ac = c - a, ap = p - a;
        const double d1 = dot(ab, ap), d2 = dot(ac, ap);
        if (d1 <= 0.0 && d2 <= 0.0)
            return a;
        const Vector3 bp = p - b;
        const double d3 = dot(ab, bp), d4 = dot(ac, bp);
        if (d3 >= 0.0 && d4 <= d3)
            return b;
        const double vc = d1 * d4 - d3 * d2;
        if (vc <= 0.0 && d1 >= 0.0 && d3 <= 0.0)
            return d1 - d3 != 0.0 ? a + ab * (d1 / (d1 - d3)) : a;
        const Vector3 cp = p - c;
        const double d5 = dot(ab, cp), d6 = dot(ac, cp);
        if (d6 >= 0.0 && d5 <= d6)
            return c;
        const double vb = d5 * d2 - d1 * d6;
        if (vb <= 0.0 && d2 >= 0.0 && d6 <= 0.0)
            return d2 - d6 != 0.0 ? a + ac * (d2 / (d2 - d6)) : a;
        const double va = d3 * d6 - d5 * d4;
        if (va <= 0.0 && d4 - d3 >= 0.0 && d5 - d6 >= 0.0) {
            const double sum = (d4 - d3) + (d5 - d6);
            return sum != 0.0 ? b + (c - b) * ((d4 - d3) / sum) : b;
        }
        const double sum = va + vb + vc;
        if (0.0 == sum)
            return a;
        return a + ab * (vb / sum) + ac * (vc / sum);
    }

    Vector3 closestOnSegment(const Vector3& p, const Vector3& a, const Vector3& b)
    {
        const Vector3 d = b - a;
        const double lengthSquared = d.lengthSquared();
        if (!(lengthSquared > 0.0))
            return a;
        return a + d * std::max(0.0, std::min(1.0, dot(p - a, d) / lengthSquared));
    }

    typedef std::array<long long, 3> Cell;

    inline Cell cellOf(const Vector3& p, double cellSize)
    {
        return { { (long long)std::floor(p.x() / cellSize), (long long)std::floor(p.y() / cellSize), (long long)std::floor(p.z() / cellSize) } };
    }

    // Nearest point of a fixed set. Queries reach at most one cell far.
    class PointGrid {
    public:
        PointGrid(const std::vector<Vector3>& points, double cellSize)
            : m_points(points)
            , m_cellSize(cellSize > 0.0 ? cellSize : 1.0)
        {
            for (size_t i = 0; i < points.size(); ++i)
                m_cells[cellOf(points[i], m_cellSize)].push_back(i);
        }

        // Index of the point nearest to `p` and at most `reach` away, the lower index when two are equally near;
        // npos when there is none.
        size_t nearest(const Vector3& p, double reach, double* distance) const
        {
            const Cell center = cellOf(p, m_cellSize);
            size_t best = npos;
            double bestSquared = reach * reach;
            for (long long x = center[0] - 1; x <= center[0] + 1; ++x)
                for (long long y = center[1] - 1; y <= center[1] + 1; ++y)
                    for (long long z = center[2] - 1; z <= center[2] + 1; ++z) {
                        const auto found = m_cells.find(Cell { { x, y, z } });
                        if (found == m_cells.end())
                            continue;
                        for (const size_t i : found->second) {
                            const double squared = (m_points[i] - p).lengthSquared();
                            if (squared < bestSquared || (squared == bestSquared && i < best)) {
                                bestSquared = squared;
                                best = i;
                            }
                        }
                    }
            if (npos != best && nullptr != distance)
                *distance = std::sqrt(bestSquared);
            return best;
        }

    private:
        const std::vector<Vector3>& m_points;
        double m_cellSize;
        std::map<Cell, std::vector<size_t>> m_cells;
    };

    std::vector<Vector3> tangentsOf(const std::vector<Vector3>& points, bool closed)
    {
        const long count = (long)points.size();
        std::vector<Vector3> tangents(points.size());
        for (long i = 0; i < count; ++i) {
            const long a = closed ? (i + count - 1) % count : std::max(0l, i - 1);
            const long b = closed ? (i + 1) % count : std::min(count - 1, i + 1);
            tangents[i] = (points[b] - points[a]).normalized();
        }
        return tangents;
    }

    void normalizeAll(std::vector<Vector3>* normals)
    {
        for (Vector3& normal : *normals)
            normal = normal.lengthSquared() > 1e-12 ? normal.normalized() : Vector3();
    }

    // --- projection onto faces ---------------------------------------------------------------------------------

    // Adds the 4-RoSy vectors of one curve to the faces within its radius. The faces are found by a flood over face
    // adjacency from the faces under the stroke, so a stroke does not pass through a thin wall onto the other side.
    void accumulateCurve(const SurfaceMesh& mesh, double h, const GuideCurve& curve,
        std::vector<double>* sumX, std::vector<double>* sumY, std::vector<double>* influence)
    {
        // The samples of a Loop curve are as dense as its edge path needs; the rows need fewer.
        const size_t step = curve.kind == GuideStroke::Loop
            ? (size_t)std::llround(GuideConstants::flowSpacing / GuideConstants::loopSpacing)
            : 1;
        std::vector<Vector3> points, tangents;
        std::vector<size_t> seeds;
        for (size_t i = 0; i < curve.points.size(); i += step) {
            points.push_back(curve.points[i]);
            tangents.push_back(curve.tangents[i]);
            seeds.push_back(curve.faces[i]);
        }
        if (!curve.closed && !curve.points.empty() && 0 != (curve.points.size() - 1) % step) {
            points.push_back(curve.points.back());
            tangents.push_back(curve.tangents.back());
            seeds.push_back(curve.faces.back());
        }
        if (points.size() < 2)
            return;

        const double radius = std::max(curve.radius, h);
        // The nearest sample of a face inside the radius is at most half a step further away than the stroke.
        const double reach = radius + GuideConstants::flowSpacing * h;
        const PointGrid grid(points, reach);
        std::vector<Vector3> seedNormals(points.size());
        std::vector<char> seen(mesh.faceCount(), 0);
        std::queue<size_t> queue;
        for (size_t i = 0; i < points.size(); ++i) {
            const size_t face = seeds[i];
            seedNormals[i] = mesh.faceNormal(face);
            if (!seen[face]) {
                seen[face] = 1;
                queue.push(face);
            }
        }
        while (!queue.empty()) {
            const size_t face = queue.front();
            queue.pop();
            const auto& triangle = mesh.triangle(face);
            const Vector3 center = (mesh.position(triangle[0]) + mesh.position(triangle[1]) + mesh.position(triangle[2])) / 3.0;
            const Vector3 normal = mesh.faceNormal(face);
            double nearest = 0.0;
            const size_t owner = grid.nearest(center, reach, &nearest);
            if (npos == owner)
                continue;
            // Distance to the tangent line at the owner, except past the ends of an open stroke.
            const Vector3 offset = center - points[owner];
            const double along = dot(offset, tangents[owner]);
            const bool atEnd = !curve.closed && (0 == owner || owner + 1 == points.size());
            const double distance = atEnd ? nearest : std::sqrt(std::max(0.0, offset.lengthSquared() - along * along));
            if (distance > radius || dot(normal, seedNormals[owner]) < 0.0)
                continue;
            const double x = distance / radius;
            const double value = curve.strength * (1.0 - x * x) * (1.0 - x * x);
            const Vector3 direction = tangents[owner] - normal * dot(tangents[owner], normal);
            if (direction.length() > 0.2) {
                const Vector3 first = mesh.edgeVector(3 * face).normalized(), second = Vector3::crossProduct(normal, first);
                const double angle = 4.0 * std::atan2(dot(direction, second), dot(direction, first));
                (*sumX)[face] += value * std::cos(angle);
                (*sumY)[face] += value * std::sin(angle);
                (*influence)[face] = std::max((*influence)[face], value);
            }
            for (size_t corner = 3 * face; corner < 3 * face + 3; ++corner) {
                const size_t neighbour = mesh.adjacentFace(corner);
                if (SurfaceMesh::npos != neighbour && !seen[neighbour]) {
                    seen[neighbour] = 1;
                    queue.push(neighbour);
                }
            }
        }
    }

    void projectCurves(const SurfaceMesh& mesh, double h, const std::vector<GuideCurve>& curves, FaceGuides* out)
    {
        const size_t faces = mesh.faceCount();
        std::vector<double> sumX(faces, 0.0), sumY(faces, 0.0), influence(faces, 0.0);
        for (const GuideCurve& curve : curves)
            accumulateCurve(mesh, h, curve, &sumX, &sumY, &influence);
        bool any = false;
        for (size_t face = 0; face < faces && !any; ++face)
            any = sumX[face] != 0.0 || sumY[face] != 0.0;
        if (!any) {
            *out = FaceGuides();
            return;
        }
        out->direction.assign(faces, Vector3());
        out->magnitude.assign(faces, 0.0);
        out->influence.swap(influence);
        for (size_t face = 0; face < faces; ++face) {
            const double length = std::hypot(sumX[face], sumY[face]);
            if (!(length > 0.0))
                continue;
            const Vector3 normal = mesh.faceNormal(face), first = mesh.edgeVector(3 * face).normalized();
            const Vector3 second = Vector3::crossProduct(normal, first);
            const double angle = 0.25 * std::atan2(sumY[face], sumX[face]);
            out->direction[face] = first * std::cos(angle) + second * std::sin(angle);
            out->magnitude[face] = length;
        }
    }

    // --- loop embedding ----------------------------------------------------------------------------------------

    struct Embedder {
        const SurfaceMesh& mesh;        // topology only: the positions are in `vertices`
        const double h;
        std::vector<Vector3>& vertices;
        std::vector<char> pinned;       // vertices on an edge path
        std::vector<char> boundary;
        IslandGuides* out;
        // Points every quarter of an edge along the boundary, and along the paths embedded so far, each with the
        // direction of its edge: what a later stroke may already be served by (GuideConstants::loopServedRim).
        std::vector<Vector3> rimPoints, rimDirections, pathPoints, pathDirections;
        std::vector<double> rimReach;   // per rim point: how far from it a stroke is still on the rim
        std::unique_ptr<PointGrid> rimGrid;

        Embedder(const SurfaceMesh& surface, double edgeLength, std::vector<Vector3>& positions, IslandGuides* guides)
            : mesh(surface)
            , h(edgeLength)
            , vertices(positions)
            , pinned(positions.size(), 0)
            , boundary(positions.size(), 0)
            , out(guides)
        {
            std::vector<std::pair<size_t, size_t>> rimEdges;
            for (size_t corner = 0; corner < mesh.cornerCount(); ++corner)
                if (mesh.isBoundaryCorner(corner)) {
                    const size_t a = mesh.cornerVertex(corner), b = mesh.cornerVertex(mesh.nextCorner(corner));
                    boundary[a] = boundary[b] = 1;
                    rimEdges.push_back({ a, b });
                }
            smoothRims(rimEdges);
            if (!rimPoints.empty())
                rimGrid.reset(new PointGrid(rimPoints, (GuideConstants::loopServedRim + GuideConstants::loopRimRough) * h));
            if (!rimReach.empty()) {
                std::vector<double> sorted = rimReach;
                std::sort(sorted.begin(), sorted.end());
                AUTO_REMESHER_LOG << "Rims: " << rimPoints.size() << " points; what they leave of their mean line, in edges: median "
                                  << sorted[sorted.size() / 2] / h - GuideConstants::loopServedRim << ", largest "
                                  << sorted.back() / h - GuideConstants::loopServedRim << std::endl;
            }
        }

        // The rims as a stroke sees them: points every quarter of an edge along the mean line of each boundary, with
        // the direction of that line and the distance that the boundary itself keeps from it (loopRimSmooth). On an
        // even rim this is the rim, a little inside it where it bends.
        void smoothRims(const std::vector<std::pair<size_t, size_t>>& edges)
        {
            std::map<size_t, std::vector<size_t>> leaving; // vertex -> boundary edges that start there
            for (size_t i = 0; i < edges.size(); ++i)
                leaving[edges[i].first].push_back(i);
            std::vector<char> taken(edges.size(), 0);
            const double step = 0.25 * h, reachLimit = (GuideConstants::loopServedRim + GuideConstants::loopRimRough) * h;
            for (size_t first = 0; first < edges.size(); ++first) {
                if (taken[first])
                    continue;
                // One boundary, in the order of its edges. A vertex where two boundaries touch has two ways on; the
                // first one that is free is taken.
                std::vector<Vector3> line(1, vertices[edges[first].first]);
                for (size_t edge = first; npos != edge;) {
                    taken[edge] = 1;
                    line.push_back(vertices[edges[edge].second]);
                    size_t next = npos;
                    const auto found = leaving.find(edges[edge].second);
                    if (found != leaving.end())
                        for (const size_t candidate : found->second)
                            if (!taken[candidate]) {
                                next = candidate;
                                break;
                            }
                    edge = next;
                }
                const bool closed = line.size() > 3 && (line.front() - line.back()).lengthSquared() == 0.0; // the same vertex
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
                const double window = std::min(GuideConstants::loopRimSmooth * h, 0.25 * total);
                const size_t samples = std::max<size_t>(1, (size_t)std::ceil(total / step));
                for (size_t k = 0; k < samples; ++k) {
                    const double s = total * ((double)k + 0.5) / (double)samples;
                    Vector3 mean, spread[9];
                    for (int j = 0; j < 9; ++j) {
                        spread[j] = at(s + window * ((double)j - 4.0) / 4.0);
                        mean += spread[j];
                    }
                    mean = mean / 9.0;
                    Vector3 direction = spread[8] - spread[0];
                    if (!(direction.length() > 1e-9 * h))
                        direction = at(s + 0.5 * step) - at(s - 0.5 * step);
                    if (!(direction.length() > 0.0))
                        continue;
                    direction = direction.normalized();
                    double rough = 0.0;
                    for (int j = 0; j < 9; ++j) {
                        const Vector3 offset = spread[j] - mean;
                        rough = std::max(rough, (offset - direction * dot(offset, direction)).length());
                    }
                    rimPoints.push_back(mean);
                    rimDirections.push_back(direction);
                    rimReach.push_back(std::min(reachLimit, GuideConstants::loopServedRim * h + rough));
                }
            }
        }

        static void alongEdge(const Vector3& a, const Vector3& b, std::vector<Vector3>* points, std::vector<Vector3>* directions)
        {
            const Vector3 direction = (b - a).normalized();
            for (const double t : { 0.125, 0.375, 0.625, 0.875 }) {
                points->push_back(a + (b - a) * t);
                directions->push_back(direction);
            }
        }

        Vector3 faceNormal(size_t face) const
        {
            const auto& triangle = mesh.triangle(face);
            return Vector3::normal(vertices[triangle[0]], vertices[triangle[1]], vertices[triangle[2]]);
        }

        bool adjacent(size_t a, size_t b) const
        {
            for (const size_t corner : mesh.cornersAroundVertex(a))
                if (mesh.cornerVertex(mesh.nextCorner(corner)) == b || mesh.cornerVertex(mesh.previousCorner(corner)) == b)
                    return true;
            return false;
        }

        void embedCurve(const GuideCurve& curve, std::vector<char>* alongRim);
        void embed(const GuideCurve& curve);
        void cutCorners(std::vector<size_t>* path, bool closed) const;
        void relax(const std::vector<size_t>& path);
    };

    // A triangle with two path edges would be flattened by the snap, so such corners are cut.
    void Embedder::cutCorners(std::vector<size_t>* chain, bool closed) const
    {
        std::vector<size_t>& path = *chain;
        for (bool changed = true; changed && path.size() > 4;) {
            changed = false;
            for (size_t i = 0; i < path.size() && !changed; ++i) {
                if (!closed && i + 2 >= path.size())
                    break;
                const size_t j = (i + 1) % path.size(), k = (i + 2) % path.size();
                if (path[i] == path[k]) {
                    path.erase(path.begin() + std::max(j, k));
                    path.erase(path.begin() + std::min(j, k));
                    changed = true;
                } else if (adjacent(path[i], path[k])) {
                    path.erase(path.begin() + j);
                    changed = true;
                }
            }
        }
    }

    // Tangential relaxation of two rings around the path repairs the triangles that the snap squeezed.
    void Embedder::relax(const std::vector<size_t>& path)
    {
        std::vector<char> ring(vertices.size(), 0);
        std::vector<size_t> members = path;
        for (const size_t vertex : path)
            ring[vertex] = 1;
        for (int round = 0; round < 2; ++round) {
            const size_t count = members.size();
            for (size_t i = 0; i < count; ++i)
                for (const size_t corner : mesh.cornersAroundVertex(members[i]))
                    for (const size_t other : { mesh.cornerVertex(mesh.nextCorner(corner)), mesh.cornerVertex(mesh.previousCorner(corner)) })
                        if (!ring[other]) {
                            ring[other] = 1;
                            members.push_back(other);
                        }
        }
        std::vector<Vector3> moved(members.size());
        for (int iteration = 0; iteration < 6; ++iteration) {
            for (size_t i = 0; i < members.size(); ++i) {
                const size_t vertex = members[i];
                moved[i] = vertices[vertex];
                if (pinned[vertex] || boundary[vertex])
                    continue;
                Vector3 center, normal;
                size_t count = 0;
                for (const size_t corner : mesh.cornersAroundVertex(vertex)) {
                    const size_t a = mesh.cornerVertex(mesh.nextCorner(corner)), b = mesh.cornerVertex(mesh.previousCorner(corner));
                    center += vertices[a];
                    ++count;
                    normal += Vector3::crossProduct(vertices[a] - vertices[vertex], vertices[b] - vertices[vertex]);
                }
                if (0 == count)
                    continue;
                normal = normal.normalized();
                const Vector3 step = center / (double)count - vertices[vertex];
                moved[i] = vertices[vertex] + (step - normal * dot(step, normal)) * 0.5;
            }
            for (size_t i = 0; i < members.size(); ++i)
                vertices[members[i]] = moved[i];
        }
    }

    // Embeds what of the curve is not served already, and holds the strokes of the paths that were made.
    //
    // A ring drawn on an open rim (a sleeve, a neck, an eye socket) used to ruin that rim: boundary vertices may not
    // carry a path, so the next row of vertices was snapped onto the boundary, which squashed and folded the
    // triangles between [bowl, ring on the rim, 5000 quads: 126 folded faces and a rim of 311 edges instead of 128].
    // A ring drawn twice did the same to the first ring's path [tube, 8000 quads: 61 poles and 20 triangles along
    // the ring, none with one ring]. Without a path of its own such a part is followed just as well: the rim and the
    // earlier path are lines of the quad mesh already.
    //
    // `alongRim` gets a flag per sample: served by a rim. Such a part gives no direction rows either (see
    // prepareIslandGuides).
    void Embedder::embedCurve(const GuideCurve& curve, std::vector<char>* alongRim)
    {
        const size_t count = curve.points.size();
        alongRim->assign(count, 0);
        const auto embedAndHold = [&](const GuideCurve& part) {
            const size_t before = out->hardEdges.size();
            embed(part);
            if (out->hardEdges.size() == before)
                return;
            for (size_t i = 0; i + 1 < part.points.size(); ++i)
                out->heldTargets.push_back({ part.points[i], part.points[i + 1] });
            if (part.closed && part.points.size() > 2)
                out->heldTargets.push_back({ part.points.back(), part.points.front() });
        };
        if (count < 4 || curve.tangents.size() != count || curve.faces.size() != count || (rimPoints.empty() && pathPoints.empty())) {
            embedAndHold(curve);
            return;
        }
        const double aligned = std::cos(GuideConstants::loopServedDegrees * 3.14159265358979323846 / 180.0);
        std::unique_ptr<PointGrid> pathGrid;
        if (!pathPoints.empty())
            pathGrid.reset(new PointGrid(pathPoints, GuideConstants::loopServedPath * h));
        std::vector<char> served(count, 0);
        for (size_t i = 0; i < count; ++i) {
            const Vector3& p = curve.points[i];
            const Vector3& tangent = curve.tangents[i];
            double away = 0.0;
            size_t found = rimGrid ? rimGrid->nearest(p, (GuideConstants::loopServedRim + GuideConstants::loopRimRough) * h, &away) : npos;
            if (npos != found && away <= rimReach[found] && std::abs(dot(tangent, rimDirections[found])) > aligned) {
                served[i] = 1;
                (*alongRim)[i] = 1;
                continue;
            }
            found = pathGrid ? pathGrid->nearest(p, GuideConstants::loopServedPath * h, nullptr) : npos;
            if (npos != found && std::abs(dot(tangent, pathDirections[found])) > aligned)
                served[i] = 1;
        }
        // Stretches of served and of other samples, around a closed curve from a place where the two meet.
        struct Run {
            size_t first, length;
            bool served;
        };
        const auto runsOf = [&](std::vector<Run>* runs) {
            runs->clear();
            size_t start = 0;
            if (curve.closed) {
                start = npos;
                for (size_t i = 0; i < count && npos == start; ++i)
                    if (served[i] != served[(i + count - 1) % count])
                        start = i;
                if (npos == start) {
                    runs->push_back({ 0, count, 0 != served[0] });
                    return;
                }
            }
            for (size_t k = 0; k < count;) {
                size_t length = 1;
                const char flag = served[(start + k) % count];
                while (k + length < count && served[(start + k + length) % count] == flag)
                    ++length;
                runs->push_back({ (start + k) % count, length, 0 != flag });
                k += length;
            }
        };
        std::vector<Run> runs;
        runsOf(&runs);
        const size_t leastServed = (size_t)std::llround(GuideConstants::loopServedLeast / GuideConstants::loopSpacing);
        const size_t leastRun = (size_t)std::llround(GuideConstants::loopLeastRun / GuideConstants::loopSpacing);
        bool changed = false;
        for (const Run& run : runs)
            if (run.served && run.length < leastServed && run.length < count) {
                for (size_t k = 0; k < run.length; ++k) {
                    served[(run.first + k) % count] = 0;
                    (*alongRim)[(run.first + k) % count] = 0;
                }
                changed = true;
            }
        if (changed)
            runsOf(&runs);
        if (1 == runs.size() && !runs[0].served) {
            embedAndHold(curve);
            return;
        }
        for (const Run& run : runs) {
            if (run.served) {
                AUTO_REMESHER_LOG << "Embedded loop: " << run.length << " samples run along a rim or an earlier path" << std::endl;
                continue;
            }
            if (run.length < leastRun)
                continue;
            GuideCurve part;
            part.kind = curve.kind;
            part.closed = false;
            part.strength = curve.strength;
            part.radius = curve.radius;
            for (size_t k = 0; k < run.length; ++k) {
                const size_t i = (run.first + k) % count;
                part.points.push_back(curve.points[i]);
                part.tangents.push_back(curve.tangents[i]);
                part.faces.push_back(curve.faces[i]);
            }
            embedAndHold(part);
        }
    }

    // Moves a path of mesh edges onto the curve: way points every few edges are joined by shortest edge paths that are
    // pulled towards the stroke, and the path vertices are then snapped onto it.
    void Embedder::embed(const GuideCurve& curve)
    {
        const std::vector<Vector3>& points = curve.points;
        const size_t count = points.size();
        if (count < 4)
            return;
        const double band = GuideConstants::loopBand * h;
        const PointGrid grid(points, band + h);

        // The vertices that may carry the path are near the stroke and are joined to it by faces on its side of the
        // surface. A vertex on the far side of a thin wall is as near, but must not be used.
        std::vector<double> distance(vertices.size(), std::numeric_limits<double>::max());
        std::vector<size_t> where(vertices.size(), npos);
        std::vector<char> usable(vertices.size(), 0), examined(vertices.size(), 0), seen(mesh.faceCount(), 0);
        std::vector<size_t> candidates, footprint;
        std::queue<size_t> queue;
        for (const size_t face : curve.faces)
            if (!seen[face]) {
                seen[face] = 1;
                queue.push(face);
            }
        while (!queue.empty()) {
            const size_t face = queue.front();
            queue.pop();
            const auto& triangle = mesh.triangle(face);
            const Vector3 center = (vertices[triangle[0]] + vertices[triangle[1]] + vertices[triangle[2]]) / 3.0;
            const size_t owner = grid.nearest(center, band + h, nullptr);
            if (npos == owner || dot(faceNormal(face), faceNormal(curve.faces[owner])) < 0.0)
                continue;
            footprint.push_back(face);
            for (const size_t vertex : triangle) {
                if (examined[vertex])
                    continue;
                examined[vertex] = 1;
                double d = 0.0;
                const size_t sample = grid.nearest(vertices[vertex], band, &d);
                if (npos == sample)
                    continue;
                distance[vertex] = d;
                where[vertex] = sample;
                if (!pinned[vertex] && !boundary[vertex]) {
                    usable[vertex] = 1;
                    candidates.push_back(vertex);
                }
            }
            for (size_t corner = 3 * face; corner < 3 * face + 3; ++corner) {
                const size_t neighbour = mesh.adjacentFace(corner);
                if (SurfaceMesh::npos != neighbour && !seen[neighbour]) {
                    seen[neighbour] = 1;
                    queue.push(neighbour);
                }
            }
        }

        // An open stroke that ends at a boundary gets a boundary vertex as its end. That vertex only slides along
        // the boundary: mirrored halves of a ring meet at the cut this way.
        size_t endVertex[2] = { npos, npos };
        Vector3 endTarget[2];
        if (!curve.closed)
            for (int side = 0; side < 2; ++side) {
                const Vector3& end = 0 == side ? points.front() : points.back();
                double best = GuideConstants::boundaryEnd * h;
                for (const size_t face : footprint)
                    for (size_t corner = 3 * face; corner < 3 * face + 3; ++corner) {
                        if (!mesh.isBoundaryCorner(corner))
                            continue;
                        const size_t a = mesh.cornerVertex(corner), b = mesh.cornerVertex(mesh.nextCorner(corner));
                        const Vector3 q = closestOnSegment(end, vertices[a], vertices[b]);
                        const double d = (q - end).length();
                        if (d > best || (d == best && npos != endVertex[side]))
                            continue;
                        const size_t vertex = (vertices[a] - q).lengthSquared() <= (vertices[b] - q).lengthSquared() ? a : b;
                        if (pinned[vertex])
                            continue;
                        best = d;
                        endVertex[side] = vertex;
                        endTarget[side] = q;
                    }
            }
        if (npos != endVertex[0] && endVertex[0] == endVertex[1])
            return;
        for (int side = 0; side < 2; ++side)
            if (npos != endVertex[side]) {
                const size_t vertex = endVertex[side];
                usable[vertex] = 1;
                where[vertex] = 0 == side ? 0 : count - 1;
                distance[vertex] = (vertices[vertex] - points[where[vertex]]).length();
            }
        if (candidates.empty())
            return;

        const auto nearestUsable = [&](const Vector3& p) {
            size_t best = candidates.front();
            double bestSquared = std::numeric_limits<double>::max();
            for (const size_t vertex : candidates) {
                const double squared = (vertices[vertex] - p).lengthSquared();
                if (squared < bestSquared) {
                    bestSquared = squared;
                    best = vertex;
                }
            }
            return best;
        };
        const size_t stride = (size_t)std::llround(GuideConstants::loopWayPoints / GuideConstants::loopSpacing);
        std::vector<size_t> way;
        for (size_t i = 0; i < count; i += stride)
            way.push_back(nearestUsable(points[i]));
        way.push_back(curve.closed ? way.front() : nearestUsable(points.back()));
        if (npos != endVertex[0])
            way.front() = endVertex[0];
        if (npos != endVertex[1])
            way.back() = endVertex[1];

        // Shortest edge paths between the way points. A vertex is used once, so a leg cannot run back along the one
        // before it. A way point that cannot be reached starts a new chain.
        typedef std::pair<double, size_t> Item;
        std::vector<double> cost(vertices.size(), std::numeric_limits<double>::max());
        std::vector<size_t> from(vertices.size(), npos), touched;
        std::vector<char> used(vertices.size(), 0);
        std::vector<std::vector<size_t>> chains(1, std::vector<size_t>(1, way[0]));
        used[way[0]] = 1;
        for (size_t k = 0; k + 1 < way.size(); ++k) {
            const size_t source = chains.back().back(), target = way[k + 1];
            const bool closing = curve.closed && k + 2 == way.size();
            if (source == target || (used[target] && !closing))
                continue;
            for (const size_t vertex : touched) {
                cost[vertex] = std::numeric_limits<double>::max();
                from[vertex] = npos;
            }
            touched.clear();
            std::priority_queue<Item, std::vector<Item>, std::greater<Item>> open;
            cost[source] = 0.0;
            touched.push_back(source);
            open.push({ 0.0, source });
            while (!open.empty() && open.top().second != target) {
                const Item item = open.top();
                open.pop();
                if (item.first > cost[item.second])
                    continue;
                for (const size_t corner : mesh.cornersAroundVertex(item.second))
                    for (const size_t other : { mesh.cornerVertex(mesh.nextCorner(corner)), mesh.cornerVertex(mesh.previousCorner(corner)) }) {
                        if (!usable[other] || (used[other] && other != target))
                            continue;
                        const double off = distance[other] / h;
                        const double next = item.first + (vertices[other] - vertices[item.second]).length() * (1.0 + 4.0 * off * off);
                        if (next < cost[other]) {
                            if (std::numeric_limits<double>::max() == cost[other])
                                touched.push_back(other);
                            cost[other] = next;
                            from[other] = item.second;
                            open.push({ next, other });
                        }
                    }
            }
            std::vector<size_t> part;
            size_t at = target;
            while (at != source && npos != from[at]) {
                part.push_back(at);
                at = from[at];
            }
            if (at != source) {
                AUTO_REMESHER_LOG << "Embedded loop: gap at way point " << k << std::endl;
                if (!used[target]) {
                    chains.push_back(std::vector<size_t>(1, target));
                    used[target] = 1;
                }
                continue;
            }
            for (const size_t vertex : part)
                used[vertex] = 1;
            chains.back().insert(chains.back().end(), part.rbegin(), part.rend());
        }
        if (chains.size() > 1 && chains.back().back() == chains.front().front()) {
            // The last chain of a closed stroke runs into the first one.
            chains.back().insert(chains.back().end(), chains.front().begin() + 1, chains.front().end());
            chains.front().swap(chains.back());
            chains.pop_back();
        }

        const long long samples = (long long)count;
        const long long window = (long long)(3 * stride / 4);
        const auto sample = [&](long long index) {
            return curve.closed ? (size_t)(((index % samples) + samples) % samples)
                                : (size_t)std::max(0ll, std::min(samples - 1, index));
        };
        for (std::vector<size_t>& path : chains) {
            const bool closed = curve.closed && path.size() > 3 && path.front() == path.back();
            if (closed)
                path.pop_back();
            cutCorners(&path, closed);
            if (path.size() < (closed ? 3u : 2u))
                continue;
            // Snap each vertex to the nearest sample ahead of the one before it: the order along the stroke is kept
            // and no two vertices land on one point, also where the stroke comes close to itself.
            const long long first = (long long)where[path[0]];
            long long previous = first;
            for (size_t i = 0; i < path.size(); ++i) {
                const size_t vertex = path[i];
                long long index = previous;
                if (i > 0) {
                    const long long last = (curve.closed ? first + samples - 1 : samples - 1) - (long long)(path.size() - 1 - i);
                    double bestSquared = std::numeric_limits<double>::max();
                    index = std::min(previous + 1, std::max(previous, last));
                    for (long long j = previous + 1; j <= std::min(previous + window, last); ++j) {
                        const double squared = (points[sample(j)] - vertices[vertex]).lengthSquared();
                        if (squared < bestSquared) {
                            bestSquared = squared;
                            index = j;
                        }
                    }
                }
                previous = index;
                if (vertex == endVertex[0] && 0 == i)
                    vertices[vertex] = endTarget[0];
                else if (vertex == endVertex[1] && i + 1 == path.size())
                    vertices[vertex] = endTarget[1];
                else
                    vertices[vertex] = points[sample(index)];
                pinned[vertex] = 1;
            }
            for (size_t i = 0; i + 1 < path.size() + (closed ? 1 : 0); ++i) {
                out->hardEdges.insert(edgeKey(path[i], path[(i + 1) % path.size()]));
                alongEdge(vertices[path[i]], vertices[path[(i + 1) % path.size()]], &pathPoints, &pathDirections);
            }
            relax(path);
            AUTO_REMESHER_LOG << "Embedded loop: " << path.size() << " vertices" << (closed ? ", closed" : "") << std::endl;
        }
    }

    // --- strokes -----------------------------------------------------------------------------------------------

    double strokeLength(const std::vector<Vector3>& points, bool closed)
    {
        double total = 0.0;
        for (size_t i = 0; i + 1 < points.size(); ++i)
            total += (points[i + 1] - points[i]).length();
        if (closed && points.size() > 1)
            total += (points.front() - points.back()).length();
        return total;
    }

}

size_t strokeIntervals(const std::vector<Vector3>& points, bool closed, double spacing)
{
    const double total = strokeLength(points, closed);
    if (!(total > 0.0) || !(spacing > 0.0))
        return 0;
    // The upper limit only keeps a senseless spacing from using up the memory.
    return (size_t)std::max(2.0, std::min(1.0e6, std::ceil(total / spacing)));
}

void resampleStroke(const std::vector<Vector3>& points, const std::vector<Vector3>& normals, bool closed,
    size_t intervals, std::vector<Vector3>* outPoints, std::vector<Vector3>* outNormals)
{
    std::vector<Vector3> in = points;
    std::vector<Vector3> inNormals = normals.size() == points.size() ? normals : std::vector<Vector3>(points.size());
    if (closed && !in.empty()) {
        in.push_back(in.front());
        inNormals.push_back(inNormals.front());
    }
    std::vector<Vector3> resultPoints, resultNormals;
    double total = 0.0;
    for (size_t i = 0; i + 1 < in.size(); ++i)
        total += (in[i + 1] - in[i]).length();
    if (in.size() >= 2 && total > 0.0 && intervals > 0) {
        const size_t count = closed ? intervals : intervals + 1;
        resultPoints.reserve(count);
        resultNormals.reserve(count);
        double walked = 0.0;
        size_t segment = 0;
        for (size_t k = 0; k < count; ++k) {
            const double at = total * (double)k / (double)intervals;
            while (segment + 2 < in.size() && walked + (in[segment + 1] - in[segment]).length() < at) {
                walked += (in[segment + 1] - in[segment]).length();
                ++segment;
            }
            const double length = (in[segment + 1] - in[segment]).length();
            const double t = length > 0.0 ? std::max(0.0, std::min(1.0, (at - walked) / length)) : 0.0;
            resultPoints.push_back(in[segment] * (1.0 - t) + in[segment + 1] * t);
            resultNormals.push_back(inNormals[segment] * (1.0 - t) + inNormals[segment + 1] * t);
        }
        if (!closed) {
            // The ends of an open stroke stay where they are, without rounding.
            resultPoints.back() = in.back();
            resultNormals.back() = inNormals.back();
        }
    }
    outPoints->swap(resultPoints);
    outNormals->swap(resultNormals);
}

void filterStroke(std::vector<Vector3>* points, std::vector<Vector3>* normals, bool closed,
    double h, int rounds, int passes)
{
    for (int round = 0; round < rounds; ++round) {
        std::vector<Vector3> filtered, filteredNormals;
        resampleStroke(*points, *normals, closed,
            strokeIntervals(*points, closed, GuideConstants::filterSpacing * h), &filtered, &filteredNormals);
        const long count = (long)filtered.size();
        if (count < 5)
            return;
        std::vector<Vector3> next(filtered), nextNormals(filteredNormals);
        for (int pass = 0; pass < passes; ++pass) {
            for (long i = 0; i < count; ++i) {
                if (!closed && (0 == i || count - 1 == i)) {
                    next[i] = filtered[i];
                    nextNormals[i] = filteredNormals[i];
                    continue;
                }
                const long a = (i + count - 1) % count, b = (i + 1) % count;
                next[i] = filtered[i] * 0.5 + (filtered[a] + filtered[b]) * 0.25;
                nextNormals[i] = filteredNormals[i] * 0.5 + (filteredNormals[a] + filteredNormals[b]) * 0.25;
            }
            filtered.swap(next);
            filteredNormals.swap(nextNormals);
        }
        points->swap(filtered);
        normals->swap(filteredNormals);
    }
}

std::vector<std::vector<GuideCurve>> assignGuideCurves(const std::vector<GuideStroke>& strokes,
    const std::vector<IslandMesh>& islands, double h)
{
    std::vector<std::vector<GuideCurve>> result(islands.size());
    const auto guides = [](const GuideStroke& stroke) {
        return (GuideStroke::Flow == stroke.kind || GuideStroke::Loop == stroke.kind)
            && stroke.strength > 0.0 && stroke.points.size() >= 2;
    };
    if (!(h > 0.0) || islands.empty() || std::none_of(strokes.begin(), strokes.end(), guides))
        return result;

    std::vector<std::unique_ptr<TriangleSearch>> searches(islands.size());
    tbb::parallel_for(tbb::blocked_range<size_t>(0, islands.size()), [&](const tbb::blocked_range<size_t>& range) {
        for (size_t i = range.begin(); i != range.end(); ++i)
            if (!islands[i].triangles->empty())
                searches[i].reset(new TriangleSearch(*islands[i].vertices, *islands[i].triangles));
    });

    for (const GuideStroke& stroke : strokes) {
        if (!guides(stroke))
            continue;
        const bool loop = GuideStroke::Loop == stroke.kind;
        std::vector<Vector3> strong = stroke.points;
        std::vector<Vector3> strongNormals = stroke.normals.size() == stroke.points.size() ? stroke.normals : std::vector<Vector3>(stroke.points.size());
        std::vector<Vector3> light = strong, lightNormals = strongNormals;
        filterStroke(&strong, &strongNormals, stroke.closed, h, GuideConstants::strongRounds, GuideConstants::strongPasses);
        std::vector<Vector3> points, normals, tangents;
        if (loop) {
            // Positions of the light filter with the tangents of the strong one at the same normalised arc length.
            filterStroke(&light, &lightNormals, stroke.closed, h, GuideConstants::lightRounds, GuideConstants::lightPasses);
            const size_t intervals = strokeIntervals(light, stroke.closed, GuideConstants::loopSpacing * h);
            resampleStroke(light, lightNormals, stroke.closed, intervals, &points, &normals);
            std::vector<Vector3> smooth, unused;
            resampleStroke(strong, strongNormals, stroke.closed, intervals, &smooth, &unused);
            if (smooth.size() != points.size())
                continue;
            tangents = tangentsOf(smooth, stroke.closed);
        } else {
            resampleStroke(strong, strongNormals, stroke.closed,
                strokeIntervals(strong, stroke.closed, GuideConstants::flowSpacing * h), &points, &normals);
            tangents = tangentsOf(points, stroke.closed);
        }
        const size_t count = points.size();
        if (count < 2)
            continue;
        normalizeAll(&normals);

        // The island with the nearest accepted face, the lower index when two are equally near.
        std::vector<size_t> island(count, npos), face(count, npos);
        const double reach = GuideConstants::offSurface * h;
        tbb::parallel_for(tbb::blocked_range<size_t>(0, count), [&](const tbb::blocked_range<size_t>& range) {
            for (size_t i = range.begin(); i != range.end(); ++i) {
                double best = reach;
                for (size_t k = 0; k < searches.size(); ++k) {
                    if (!searches[k] || searches[k]->boxDistance(points[i]) > best)
                        continue;
                    size_t found = npos;
                    double distance = 0.0;
                    if (searches[k]->nearest(points[i], normals[i], best, &found, &distance)
                        && (distance < best || npos == island[i])) {
                        best = distance;
                        island[i] = k;
                        face[i] = found;
                    }
                }
            }
        });

        // Cut the stroke where the island changes or where it left the surface.
        size_t first = 0;
        bool whole = npos != island[0];
        for (size_t i = 1; i < count && whole; ++i)
            whole = island[i] == island[0];
        if (!whole && stroke.closed) {
            // Start at a cut, so that a run across the first point stays in one piece.
            while (first < count && island[first] == island[(first + count - 1) % count])
                ++first;
        }
        for (size_t walked = 0; walked < count;) {
            const size_t start = (first + walked) % count;
            size_t length = 1;
            while (walked + length < count && island[(first + walked + length) % count] == island[start])
                ++length;
            walked += length;
            if (npos == island[start] || length < 2)
                continue;
            GuideCurve curve;
            curve.kind = stroke.kind;
            curve.closed = whole && stroke.closed;
            curve.strength = std::min(1.0, stroke.strength);
            curve.radius = stroke.radius;
            for (size_t i = 0; i < length; ++i) {
                const size_t index = (start + i) % count;
                curve.points.push_back(points[index]);
                curve.tangents.push_back(tangents[index]);
                curve.faces.push_back(face[index]);
            }
            result[island[start]].push_back(std::move(curve));
        }
    }
    return result;
}

void prepareIslandGuides(const std::vector<Vector3>& vertices,
    const std::vector<std::vector<size_t>>& triangles,
    const std::vector<GuideCurve>& curves, IslandGuides* guides)
{
    *guides = IslandGuides();
    if (curves.empty() || triangles.empty())
        return;
    const SurfaceMesh mesh(vertices, triangles);
    const double h = mesh.averageEdgeLength();
    if (mesh.faceCount() != triangles.size() || !(h > 0.0))
        return;

    std::vector<Vector3> embedded = vertices;
    // The curves that give direction rows: all of them, but of a Loop stroke only what does not run along a rim.
    // There the field belongs to the edges of the rim. On an even rim the rows would say the same; on a jagged one
    // they say the mean line and work against the edges. [Icosphere with a cap of faces deleted, ring on the
    // outline, 5000 quads: with rows along the outline the rim had up to 381 faces under a third of the usual
    // size, 44 without the stroke.]
    std::vector<GuideCurve> rowCurves;
    {
        Embedder embedder(mesh, h, embedded, guides);
        std::vector<char> rim;
        for (const GuideCurve& curve : curves) {
            if (GuideStroke::Loop != curve.kind) {
                rowCurves.push_back(curve);
                continue;
            }
            embedder.embedCurve(curve, &rim);
            const size_t count = curve.points.size();
            if (rim.size() != count || std::find(rim.begin(), rim.end(), (char)1) == rim.end()) {
                rowCurves.push_back(curve);
                continue;
            }
            // What is left, as open pieces, from the end of a stretch along a rim around to the next one.
            size_t start = 0;
            if (curve.closed)
                while (start < count && !(rim[start] && !rim[(start + 1) % count]))
                    ++start;
            if (start == count)
                continue; // all of it
            const size_t least = 2 * (size_t)std::llround(GuideConstants::flowSpacing / GuideConstants::loopSpacing);
            GuideCurve piece;
            const auto flush = [&]() {
                if (piece.points.size() >= least)
                    rowCurves.push_back(piece);
                piece.points.clear();
                piece.tangents.clear();
                piece.faces.clear();
            };
            piece.kind = curve.kind;
            piece.closed = false;
            piece.strength = curve.strength;
            piece.radius = curve.radius;
            for (size_t k = 0; k < count; ++k) {
                const size_t i = curve.closed ? (start + 1 + k) % count : k;
                if (rim[i]) {
                    flush();
                    continue;
                }
                piece.points.push_back(curve.points[i]);
                piece.tangents.push_back(curve.tangents[i]);
                piece.faces.push_back(curve.faces[i]);
            }
            flush();
        }
    }
    if (guides->hardEdges.empty()) {
        projectCurves(mesh, h, rowCurves, &guides->faces);
        return;
    }
    for (const auto& edge : guides->hardEdges)
        guides->heldCurves.push_back({ embedded[edge.first], embedded[edge.second] });
    // The rows are made for the mesh that will be solved, which is the one with the paths in it.
    projectCurves(SurfaceMesh(embedded, triangles), h, rowCurves, &guides->faces);
    guides->vertices.swap(embedded);
}

// --- painted size ---------------------------------------------------------------------------------------------------

SizeField::SizeField(const std::vector<GuideStroke>& strokes)
{
    for (const GuideStroke& stroke : strokes) {
        if (GuideStroke::Density != stroke.kind || stroke.points.empty() || !(stroke.radius > 0.0)
            || !(stroke.strength > 0.0) || !(stroke.sizeMultiplier > 0.0) || 1.0 == stroke.sizeMultiplier)
            continue;
        Stroke item;
        item.radius = stroke.radius;
        item.logMultiplier = std::min(1.0, stroke.strength) * std::log(stroke.sizeMultiplier);
        item.points = stroke.points;
        item.normals = stroke.normals.size() == stroke.points.size() ? stroke.normals : std::vector<Vector3>(stroke.points.size());
        if (stroke.closed && item.points.size() > 2) {
            item.points.push_back(item.points.front());
            item.normals.push_back(item.normals.front());
        }
        item.lower = item.upper = item.points.front();
        for (const Vector3& point : item.points)
            for (size_t axis = 0; axis < 3; ++axis) {
                item.lower[axis] = std::min(item.lower[axis], point[axis]);
                item.upper[axis] = std::max(item.upper[axis], point[axis]);
            }
        for (size_t axis = 0; axis < 3; ++axis) {
            item.lower[axis] -= 1.2 * item.radius;
            item.upper[axis] += 1.2 * item.radius;
        }
        m_strokes.push_back(std::move(item));
    }
}

double SizeField::logSize(const Vector3& point, const Vector3& normal) const
{
    double finer = 0.0, coarser = 0.0;
    for (const Stroke& stroke : m_strokes) {
        bool outside = false;
        for (size_t axis = 0; axis < 3 && !outside; ++axis)
            outside = point[axis] < stroke.lower[axis] || point[axis] > stroke.upper[axis];
        if (outside)
            continue;
        const double outer = 1.2 * stroke.radius, inner = 0.8 * stroke.radius;
        double nearestSquared = outer * outer;
        bool found = false;
        const size_t segments = std::max<size_t>(1, stroke.points.size() - 1);
        for (size_t i = 0; i < segments; ++i) {
            const size_t j = std::min(i + 1, stroke.points.size() - 1);
            // The part of the stroke on the other side of a thin wall does not count.
            if (dot(stroke.normals[i] + stroke.normals[j], normal) < 0.0)
                continue;
            const double squared = (closestOnSegment(point, stroke.points[i], stroke.points[j]) - point).lengthSquared();
            if (squared < nearestSquared) {
                nearestSquared = squared;
                found = true;
            }
        }
        if (!found)
            continue;
        // w = 1 - smoothstep(0.8 R, 1.2 R, d)
        const double t = std::max(0.0, std::min(1.0, (std::sqrt(nearestSquared) - inner) / (outer - inner)));
        const double value = stroke.logMultiplier * (1.0 - t * t * (3.0 - 2.0 * t));
        if (value < 0.0)
            finer = std::min(finer, value);
        else
            coarser = std::max(coarser, value);
    }
    return finer + coarser;
}

// --- searches -------------------------------------------------------------------------------------------------------

struct TriangleSearch::Data {
    const std::vector<Vector3>& vertices;
    const std::vector<std::vector<size_t>>& triangles;
    std::vector<AxisAlignedBoudingBox> boxes;
    std::vector<Vector3> normals;
    std::unique_ptr<AxisAlignedBoudingBoxTree> tree;
    Vector3 lower, upper;
    double firstRadius = 0.0;

    Data(const std::vector<Vector3>& meshVertices, const std::vector<std::vector<size_t>>& meshTriangles)
        : vertices(meshVertices)
        , triangles(meshTriangles)
    {
    }
};

TriangleSearch::TriangleSearch(const std::vector<Vector3>& vertices, const std::vector<std::vector<size_t>>& triangles)
    : m_data(new Data(vertices, triangles))
{
    Data& data = *m_data;
    data.boxes.resize(triangles.size());
    data.normals.resize(triangles.size());
    std::vector<size_t> indices(triangles.size());
    AxisAlignedBoudingBox outer;
    double edgeSum = 0.0;
    for (size_t i = 0; i < triangles.size(); ++i) {
        const auto& triangle = triangles[i];
        for (size_t k = 0; k < 3; ++k) {
            const Vector3& p = vertices[triangle[k]];
            const ::Vector3 corner(p.x(), p.y(), p.z());
            data.boxes[i].update(corner);
            outer.update(corner);
            edgeSum += (vertices[triangle[(k + 1) % 3]] - p).length();
        }
        data.boxes[i].updateCenter();
        data.normals[i] = Vector3::normal(vertices[triangle[0]], vertices[triangle[1]], vertices[triangle[2]]);
        indices[i] = i;
    }
    outer.updateCenter();
    if (!triangles.empty()) {
        data.lower = Vector3(outer.lowerBound().x(), outer.lowerBound().y(), outer.lowerBound().z());
        data.upper = Vector3(outer.upperBound().x(), outer.upperBound().y(), outer.upperBound().z());
        data.firstRadius = 0.5 * edgeSum / (3.0 * triangles.size());
    }
    data.tree.reset(new AxisAlignedBoudingBoxTree(&data.boxes, indices, outer));
}

TriangleSearch::~TriangleSearch() = default;

double TriangleSearch::boxDistance(const Vector3& point) const
{
    double squared = 0.0;
    for (size_t axis = 0; axis < 3; ++axis) {
        const double outside = std::max(0.0, std::max(m_data->lower[axis] - point[axis], point[axis] - m_data->upper[axis]));
        squared += outside * outside;
    }
    return std::sqrt(squared);
}

bool TriangleSearch::nearest(const Vector3& point, const Vector3& normal, double reach,
    size_t* face, double* distance) const
{
    const Data& data = *m_data;
    if (data.triangles.empty() || !(reach > 0.0))
        return false;
    const bool sided = normal.lengthSquared() > 0.25;
    size_t best = npos;
    double bestSquared = std::numeric_limits<double>::max();
    // A triangle nearer than the half size of the query box always touches the box, so the search is over as soon
    // as the best candidate is that near.
    for (double radius = std::min(reach, std::max(data.firstRadius, 1e-9 * reach));; radius = std::min(reach, 2.0 * radius)) {
        std::vector<AxisAlignedBoudingBox> queryBoxes(1);
        queryBoxes[0].update(::Vector3(point.x() - radius, point.y() - radius, point.z() - radius));
        queryBoxes[0].update(::Vector3(point.x() + radius, point.y() + radius, point.z() + radius));
        queryBoxes[0].updateCenter();
        const AxisAlignedBoudingBoxTree queryTree(&queryBoxes, { 0 }, queryBoxes[0]);
        std::vector<std::pair<size_t, size_t>> pairs;
        data.tree->test(data.tree->root(), queryTree.root(), &queryBoxes, &pairs);
        for (const auto& pair : pairs) {
            const size_t candidate = pair.first;
            if (sided && dot(data.normals[candidate], normal) < 0.0)
                continue;
            const auto& triangle = data.triangles[candidate];
            const double squared = (closestOnTriangle(point, data.vertices[triangle[0]], data.vertices[triangle[1]], data.vertices[triangle[2]]) - point).lengthSquared();
            if (squared < bestSquared || (squared == bestSquared && candidate < best)) {
                bestSquared = squared;
                best = candidate;
            }
        }
        if (bestSquared <= radius * radius || radius >= reach)
            break;
    }
    if (npos == best || bestSquared > reach * reach)
        return false;
    *face = best;
    *distance = std::sqrt(bestSquared);
    return true;
}

struct SegmentSearch::Data {
    std::vector<std::pair<Vector3, Vector3>> segments;
    double cellSize = 1.0;
    std::map<Cell, std::vector<size_t>> cells;
    std::vector<size_t> large; // segments that span too many cells to be worth sorting in
};

SegmentSearch::SegmentSearch(const std::vector<std::pair<Vector3, Vector3>>& segments, double cellSize)
    : m_data(new Data)
{
    Data& data = *m_data;
    data.segments = segments;
    data.cellSize = cellSize > 0.0 ? cellSize : 1.0;
    for (size_t i = 0; i < segments.size(); ++i) {
        Vector3 lower = segments[i].first, upper = segments[i].first;
        for (size_t axis = 0; axis < 3; ++axis) {
            lower[axis] = std::min(lower[axis], segments[i].second[axis]);
            upper[axis] = std::max(upper[axis], segments[i].second[axis]);
        }
        const Cell from = cellOf(lower, data.cellSize), to = cellOf(upper, data.cellSize);
        if ((to[0] - from[0] + 1) * (to[1] - from[1] + 1) * (to[2] - from[2] + 1) > 512) {
            data.large.push_back(i);
            continue;
        }
        for (long long x = from[0]; x <= to[0]; ++x)
            for (long long y = from[1]; y <= to[1]; ++y)
                for (long long z = from[2]; z <= to[2]; ++z)
                    data.cells[Cell { { x, y, z } }].push_back(i);
    }
}

SegmentSearch::~SegmentSearch() = default;

bool SegmentSearch::empty() const
{
    return m_data->segments.empty();
}

bool SegmentSearch::closest(const Vector3& point, double reach, Vector3* closestPoint, double* distance,
    size_t* segment) const
{
    const Data& data = *m_data;
    if (data.segments.empty() || !(reach >= 0.0))
        return false;
    bool found = false;
    double bestSquared = reach * reach;
    size_t bestIndex = 0;
    Vector3 best;
    const auto consider = [&](size_t i) {
        const Vector3 q = closestOnSegment(point, data.segments[i].first, data.segments[i].second);
        const double squared = (q - point).lengthSquared();
        if (squared < bestSquared || (squared == bestSquared && (!found || i < bestIndex))) {
            bestSquared = squared;
            bestIndex = i;
            best = q;
            found = true;
        }
    };
    for (const size_t i : data.large)
        consider(i);
    const Vector3 corner(reach, reach, reach);
    const Cell from = cellOf(point - corner, data.cellSize), to = cellOf(point + corner, data.cellSize);
    if ((double)(to[0] - from[0] + 1) * (double)(to[1] - from[1] + 1) * (double)(to[2] - from[2] + 1) > (double)data.cells.size() * 8.0) {
        // The query covers more cells than there are: walk the cells instead.
        for (const auto& cell : data.cells) {
            bool inside = true;
            for (size_t axis = 0; axis < 3 && inside; ++axis)
                inside = cell.first[axis] >= from[axis] && cell.first[axis] <= to[axis];
            if (inside)
                for (const size_t i : cell.second)
                    consider(i);
        }
    } else {
        for (long long x = from[0]; x <= to[0]; ++x)
            for (long long y = from[1]; y <= to[1]; ++y)
                for (long long z = from[2]; z <= to[2]; ++z) {
                    const auto cell = data.cells.find(Cell { { x, y, z } });
                    if (cell != data.cells.end())
                        for (const size_t i : cell->second)
                            consider(i);
                }
    }
    if (!found)
        return false;
    if (nullptr != closestPoint)
        *closestPoint = best;
    if (nullptr != distance)
        *distance = std::sqrt(bestSquared);
    if (nullptr != segment)
        *segment = bestIndex;
    return true;
}

}

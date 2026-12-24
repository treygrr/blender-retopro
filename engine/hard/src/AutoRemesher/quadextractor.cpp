/*
 *  Copyright (c) 2026 Jeremy HU <jeremy-at-dust3d dot org>. All rights reserved. 
 *
 *  Permission is hereby granted, free of charge, to any person obtaining a copy
 *  of this software and associated documentation files (the "Software"), to deal
 *  in the Software without restriction, including without limitation the rights
 *  to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 *  copies of the Software, and to permit persons to whom the Software is
 *  furnished to do so, subject to the following conditions:
 *  The above copyright notice and this permission notice shall be included in all
 *  copies or substantial portions of the Software.
 *  THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 *  IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 *  FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 *  AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 *  LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 *  OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 *  SOFTWARE.
 */
#include <AutoRemesher/Double>
#include <AutoRemesher/MeshSeparator>
#include <AutoRemesher/EngineLog>
#include <AutoRemesher/PositionKey>
#include <AutoRemesher/QuadExtractor>
#include <algorithm>
#include <cmath>
#include <axisalignedboundingbox.h>
#include <axisalignedboundingboxtree.h>
#include <iostream>
#include <limits>
#include <map>
#include <set>
#include <tuple>
#if defined(__has_include)
#if __has_include(<oneapi/tbb/blocked_range.h>)
#include <oneapi/tbb/blocked_range.h>
#include <oneapi/tbb/parallel_for.h>
#else
#include <tbb/blocked_range.h>
#include <tbb/parallel_for.h>
#endif
#else
#include <tbb/blocked_range.h>
#include <tbb/parallel_for.h>
#endif
#include <unordered_map>
#include <unordered_set>

// RetoPro: the text of this file, a line or more for every step, loop and hole, goes to stderr only with
// RETOPRO_ENGINE_LOG=1 (ENGINE_CONTRACT section 12). Upstream wrote it always.
#define ENGINE_LOG if (!::AutoRemesher::verboseLog()) { } else std::cerr

namespace AutoRemesher {

bool QuadExtractor::extract()
{
    // The fractions are the measured share of extraction each step costs.  The
    // topology cleanup passes at the end are over half of it, so they report
    // individually instead of as one long silent block.
    const auto report = [this](float fraction, const char* name) {
        if (m_progressHandler)
            m_progressHandler(fraction, name);
    };

    prepareRules();
    m_capFaces.clear();
    report(0.0f, "Extracting connections");
    ENGINE_LOG << "Extract connections..." << std::endl;
    std::vector<Vector3> crossPoints;
    std::vector<size_t> crossPointSourceTriangles;
    std::set<std::pair<size_t, size_t>> connections;
    extractConnections(&crossPoints, &crossPointSourceTriangles, &connections);
    report(0.07f, "Holding singular lines");
    holdSingularLines(&crossPoints, &crossPointSourceTriangles, &connections);
    m_extractedConnections.clear();
    m_extractedConnectionMoved.clear();
    m_extractedConnections.reserve(connections.size());
    std::vector<uint8_t> triangleMoved;
    if (nullptr != m_originalTriangleUvs
        && m_originalTriangleUvs->size() == m_triangleUvs->size()) {
        triangleMoved.assign(m_triangleUvs->size(), 0);
        for (size_t i = 0; i < triangleMoved.size(); ++i) {
            const auto& before = (*m_originalTriangleUvs)[i];
            const auto& after = (*m_triangleUvs)[i];
            for (size_t k = 0; k < 3 && k < before.size() && k < after.size(); ++k) {
                if (before[k].x() != after[k].x() || before[k].y() != after[k].y()) {
                    triangleMoved[i] = 1;
                    break;
                }
            }
        }
    }
    m_extractedConnectionMoved.reserve(connections.size());
    for (const auto& connection : connections) {
        m_extractedConnections.emplace_back(crossPoints[connection.first],
            crossPoints[connection.second]);
        const auto edge = std::make_pair(std::min(connection.first, connection.second),
            std::max(connection.first, connection.second));
        if (m_addedConnections.end() != m_addedConnections.find(edge)) {
            m_extractedConnectionMoved.push_back(2);
        } else if (!triangleMoved.empty()) {
            const size_t firstTriangle = crossPointSourceTriangles[connection.first];
            const size_t secondTriangle = crossPointSourceTriangles[connection.second];
            m_extractedConnectionMoved.push_back(
                (triangleMoved[firstTriangle] || triangleMoved[secondTriangle]) ? 1 : 0);
        } else {
            m_extractedConnectionMoved.push_back(0);
        }
    }
    ENGINE_LOG << "Extract connections done" << std::endl;

#if AUTO_REMESHER_DEV
    {
        FILE* fp = fopen("debug-quadextractor-connections.obj", "wb");
        for (size_t i = 0; i < crossPoints.size(); ++i) {
            const auto& vertex = crossPoints[i];
            fprintf(fp, "v %f %f %f\n", vertex.x(), vertex.y(), vertex.z());
        }
        for (const auto& it : connections) {
            fprintf(fp, "l %zu %zu\n", 1 + it.first, 1 + it.second);
        }
        fclose(fp);
    }
#endif

    report(0.21f, "Extracting edges");
    ENGINE_LOG << "Extract edges..." << std::endl;
    std::unordered_map<size_t, std::unordered_set<size_t>> edgeConnectMap;
    collectRimCorners(crossPoints);
    extractEdges(connections, &edgeConnectMap);
    if (collapseShortEdges(&crossPoints, &edgeConnectMap))
        simplifyGraph(edgeConnectMap);
    collapseTriangles(&crossPoints, &edgeConnectMap);
    if (removeSingleEndpoints(&crossPoints, &edgeConnectMap))
        simplifyGraph(edgeConnectMap);

    ENGINE_LOG << "Extract edges done" << std::endl;

#if AUTO_REMESHER_DEV
    {
        std::vector<Vector3> edgeVertices;
        std::unordered_map<size_t, size_t> oldToNewMap;
        auto addEdgeVertex = [&](size_t vertexIndex) {
            auto insertResult = oldToNewMap.insert({ vertexIndex, edgeVertices.size() });
            if (insertResult.second)
                edgeVertices.push_back(crossPoints[vertexIndex]);
            return insertResult.first->second;
        };
        for (const auto& it : edgeConnectMap) {
            addEdgeVertex(it.first);
            for (const auto& it2 : it.second) {
                addEdgeVertex(it2);
            }
        }
        FILE* fp = fopen("debug-quadextractor-edges.obj", "wb");
        for (size_t i = 0; i < edgeVertices.size(); ++i) {
            const auto& vertex = edgeVertices[i];
            fprintf(fp, "v %f %f %f\n", vertex.x(), vertex.y(), vertex.z());
        }
        for (const auto& it : edgeConnectMap) {
            for (const auto& it2 : it.second)
                fprintf(fp, "l %zu %zu\n", 1 + oldToNewMap[it.first], 1 + oldToNewMap[it2]);
        }
        fclose(fp);
    }
#endif

    report(0.25f, "Extracting mesh");
    ENGINE_LOG << "Extract mesh..." << std::endl;
    extractMesh(crossPoints, crossPointSourceTriangles, edgeConnectMap, &m_remeshedPolygons);
    ENGINE_LOG << "Extract mesh done" << std::endl;

    report(0.29f, "Fixing holes");
    fixHoles();

#if AUTO_REMESHER_DEV
    {
        FILE* fp = fopen("debug-quadextractor-quads-withoutfix.obj", "wb");
        for (size_t i = 0; i < m_remeshedVertices.size(); ++i) {
            const auto& vertex = m_remeshedVertices[i];
            fprintf(fp, "v %f %f %f\n", vertex.x(), vertex.y(), vertex.z());
        }
        for (const auto& it : m_remeshedPolygons) {
            fprintf(fp, "f");
            std::unordered_set<size_t> indices;
            for (const auto& v : it) {
                indices.insert(v);
                fprintf(fp, " %zu", 1 + v);
            }
            if (indices.size() != it.size()) {
                ENGINE_LOG << "Found repeated vertices in face:";
                for (const auto& v : it) {
                    ENGINE_LOG << v << " ";
                }
                ENGINE_LOG << std::endl;
            }
            fprintf(fp, "\n");
        }
        fclose(fp);
    }
#endif

    report(0.30f, "Removing non-manifold faces");
    bool changed = false;
    if (removeIsolatedFaces())
        changed = true;
    while (removeNonManifoldFaces()) {
        changed = true;
        removeIsolatedFaces();
    }

    if (changed) {
        rebuildHalfEdges();
        fixHoles();
    }
    closeLeftHoles();
    fillRimDents();
    dissolveRimVertices();

    {
        std::set<size_t> usedVertices;
        for (const auto& face : m_remeshedPolygons) {
            for (const auto& v : face)
                usedVertices.insert(v);
        }
        if (usedVertices.size() < m_remeshedVertices.size()) {
            std::vector<Vector3> compactedVertices;
            std::unordered_map<size_t, size_t> oldToNew;
            compactedVertices.reserve(usedVertices.size());
            for (const auto& oldIndex : usedVertices) {
                oldToNew[oldIndex] = compactedVertices.size();
                compactedVertices.push_back(m_remeshedVertices[oldIndex]);
            }
            for (auto& face : m_remeshedPolygons) {
                for (auto& v : face)
                    v = oldToNew[v];
            }
            m_remeshedVertices = std::move(compactedVertices);
        }
    }

    report(0.31f, "Smoothing and projecting");
    ENGINE_LOG << "Smooth and project..." << std::endl;
    smoothAndProject(5);
    ENGINE_LOG << "Smooth and project done" << std::endl;

    report(0.44f, "Splitting seven edge faces");
    splitSevenEdgeFaces();
    report(0.45f, "Splitting six edge faces");
    splitSixEdgeFaces();
    // A pentagon is the best place for a triangle to end up, it comes out of the
    // collapse as a quad, so the triangles run first and the merge takes care of
    // whatever pentagons are left over
    report(0.46f, "Cleaning up triangles");
    cleanupTriangles();
    report(0.53f, "Merging shared five edge faces");
    ProgressHandler mergeProgress;
    if (m_progressHandler) {
        mergeProgress = [this](float fraction, const char* name) {
            m_progressHandler(0.53f + (0.85f - 0.53f) * fraction, name);
        };
    }
    mergeSharedFiveEdgeFaces(mergeProgress ? &mergeProgress : nullptr);
    // Runs last, it only reconnects quad pairs, so it wants the triangles and
    // pentagons to have become quads already
    report(0.85f, "Switching high valence edges");
    switchHighValenceEdges();
    report(0.89f, "Converting triangle and five edge fans");
    convertTriangleAndFiveEdgeFans();
    report(0.93f, "Collapsing three valence diagonals");
    collapseThreeValenceDiagonals();
    report(0.95f, "Merging double shared edge quads");
    mergeDoubleSharedEdgeQuads();
    report(0.96f, "Merging three and five valence triangles");
    mergeThreeAndFiveValenceTriangles();
    report(0.97f, "Collapsing three valence corners");
    collapseThreeValenceCorners();
    report(0.98f, "Splitting high valence triangle fans");
    splitHighValenceTriangleFans();
    report(0.99f, "Collapsing three valence edge pairs");
    collapseThreeValenceEdgePairs();
    // RetoPro (round three): the clean-up passes above can open a dent in a rim that stays open again: where one
    // of them makes one vertex of a rim vertex and a vertex of the next row, or takes a face at the rim away, the
    // rim runs through vertices that lie most of a quad edge inside. snapRim() reaches half a working edge, so
    // such a vertex stayed where it was, and the mirrored halves did not meet there ("a boundary edge remains at
    // the plane"). Whether that happened was a matter of the last bit of the cover: the blob with one eye ring at
    // 2000 quads kept its symmetry with fused multiply-adds and lost it without, and with two rings and their
    // copies at 1000 quads the solve nearest to the count was lost that way. The dent rule runs again here, and
    // the faces of six and seven sides that it may make are split as they are after its first run.
    if (fillRimDents()) {
        splitSevenEdgeFaces();
        splitSixEdgeFaces();
    }
    snapRim();
    report(1.0f, "");

#if AUTO_REMESHER_DEV
    {
        FILE* fp = fopen("debug-quadextractor-quads.obj", "wb");
        for (size_t i = 0; i < m_remeshedVertices.size(); ++i) {
            const auto& vertex = m_remeshedVertices[i];
            fprintf(fp, "v %f %f %f\n", vertex.x(), vertex.y(), vertex.z());
        }
        for (const auto& it : m_remeshedPolygons) {
            fprintf(fp, "f");
            for (const auto& v : it)
                fprintf(fp, " %zu", 1 + v);
            fprintf(fp, "\n");
        }
        fclose(fp);
    }
#endif

    return true;
}

void QuadExtractor::prepareRules()
{
    m_heldGrid = SegmentGrid();
    m_boundaryGrid = SegmentGrid();
    m_rimGrid = SegmentGrid();
    m_workingEdge = 0.0;
    const bool held = nullptr != m_heldCurves && !m_heldCurves->empty();
    if ((!held && !m_keepOpenings && !m_hasCutPlane) || nullptr == m_vertices || nullptr == m_triangles)
        return;
    double total = 0.0;
    size_t count = 0;
    for (const auto& triangle : *m_triangles)
        for (size_t i = 0; i < 3; ++i) {
            total += ((*m_vertices)[triangle[i]] - (*m_vertices)[triangle[(i + 1) % 3]]).length();
            ++count;
        }
    if (0 == count || !(total > 0.0))
        return;
    m_workingEdge = total / (double)count;
    // An output vertex on a loop lies on an edge of the working mesh, so on the curve but for rounding.
    m_heldTolerance = 1e-3 * m_workingEdge;
    if (held)
        m_heldGrid.build(*m_heldCurves, m_workingEdge, 10.0 * m_heldTolerance);
    if (m_keepOpenings || m_hasCutPlane) {
        // The boundary edges of the working mesh: those with one face.
        std::vector<std::pair<uint64_t, uint64_t>> edges;
        edges.reserve(3 * m_triangles->size());
        for (const auto& triangle : *m_triangles)
            for (size_t i = 0; i < 3; ++i) {
                const size_t a = triangle[i], b = triangle[(i + 1) % 3];
                edges.push_back({ EdgeSet::key(a, b), ((uint64_t)a << 32) | (uint64_t)b });
            }
        std::sort(edges.begin(), edges.end());
        // The cut of a symmetric half is a boundary of the working mesh, but no opening of the input: an edge of
        // it lies in the plane. Without this a small hole that the extraction leaves one edge beside the cut
        // counted as an opening and stayed open (6 to 12 boundary edges in the mirrored result of the blob with
        // its mouth ring as a Loop).
        const Vector3 cutNormal = m_hasCutPlane ? Vector3(m_cutPlane[0], m_cutPlane[1], m_cutPlane[2]) : Vector3();
        const double cutLength = cutNormal.length();
        const auto inCut = [&](const Vector3& point) {
            return cutLength > 0.0
                && std::fabs(Vector3::dotProduct(cutNormal, point) - m_cutPlane[3]) <= 1e-3 * m_workingEdge * cutLength;
        };
        std::vector<HeldCurve> boundary, openings;
        for (size_t i = 0; i < edges.size();) {
            size_t j = i + 1;
            while (j < edges.size() && edges[j].first == edges[i].first)
                ++j;
            if (1 == j - i) {
                HeldCurve segment;
                segment.points = { (*m_vertices)[(size_t)(edges[i].second >> 32)], (*m_vertices)[(size_t)(edges[i].second & 0xffffffffu)] };
                if (!(inCut(segment.points[0]) && inCut(segment.points[1])))
                    openings.push_back(segment);
                boundary.push_back(std::move(segment));
            }
            i = j;
        }
        if (!openings.empty() && m_keepOpenings)
            m_boundaryGrid.build(openings, 2.0 * m_workingEdge, m_workingEdge);
        if (!boundary.empty())
            m_rimGrid.build(boundary, 2.0 * m_workingEdge, 4.0 * m_workingEdge);
    }
}

bool QuadExtractor::loopOnCutPlane(const std::vector<size_t>& loop) const
{
    if (!m_hasCutPlane || loop.size() < 2 || !(m_workingEdge > 0.0))
        return false;
    const Vector3 normal(m_cutPlane[0], m_cutPlane[1], m_cutPlane[2]);
    const double length = normal.length();
    if (!(length > 0.0))
        return false;
    const double limit = 0.25 * m_workingEdge;
    const auto near = [&](size_t vertex) {
        return std::fabs(Vector3::dotProduct(normal, m_remeshedVertices[vertex]) - m_cutPlane[3]) / length <= limit;
    };
    for (size_t i = 0; i < loop.size(); ++i)
        if (near(loop[i]) && near(loop[(i + 1) % loop.size()]))
            return true;
    return false;
}

bool QuadExtractor::loopIsRealOpening(const std::vector<size_t>& loop) const
{
    if (m_boundaryGrid.empty() || loop.empty())
        return false;
    size_t near = 0;
    for (size_t vertex : loop)
        if (m_boundaryGrid.near(m_remeshedVertices[vertex], m_workingEdge))
            ++near;
    return 2 * near >= loop.size();
}

bool QuadExtractor::heldEdge(size_t first, size_t second) const
{
    if (m_heldGrid.empty())
        return false;
    const Vector3& a = m_remeshedVertices[first];
    const Vector3& b = m_remeshedVertices[second];
    if (-1 == heldCurveAt(a) || -1 == heldCurveAt(b))
        return false;
    // Both ends are on held curves; the edge is one of a curve when it follows that curve from end to end.
    const double length = (a - b).length();
    for (size_t k = 0; k < m_heldGrid.curveCount(); ++k) {
        const GuideCurve& curve = m_heldGrid.curve(k);
        double arcA = 0.0, arcB = 0.0;
        if (curve.closest(a, &arcA) > m_heldTolerance || curve.closest(b, &arcB) > m_heldTolerance)
            continue;
        double along = std::fabs(arcA - arcB);
        if (curve.closed())
            along = std::min(along, curve.length() - along);
        if (along <= 1.5 * length)
            return true;
    }
    return false;
}

bool QuadExtractor::heldMergePosition(size_t first, size_t second, Vector3* position, bool joined) const
{
    const Vector3& a = m_remeshedVertices[first];
    const Vector3& b = m_remeshedVertices[second];
    if (m_heldGrid.empty()) {
        *position = (a + b) * 0.5;
        return true;
    }
    const int curveA = heldCurveAt(a), curveB = heldCurveAt(b);
    if (-1 == curveA && -1 == curveB) {
        *position = (a + b) * 0.5;
        return true;
    }
    // One end on a curve: the other comes to it.
    if (-1 == curveB) {
        *position = a;
        return true;
    }
    if (-1 == curveA) {
        *position = b;
        return true;
    }
    // Both on curves: only an edge of a curve may close up, and what is left of it stays on the curve. A
    // crossing of two curves stays where it is.
    if (!joined || !heldEdge(first, second) || (-2 == curveA && -2 == curveB))
        return false;
    if (-2 == curveA) {
        *position = a;
        return true;
    }
    if (-2 == curveB) {
        *position = b;
        return true;
    }
    Vector3 middle = (a + b) * 0.5;
    double arc = 0.0;
    const GuideCurve& curve = m_heldGrid.curve((size_t)curveA);
    curve.closest(middle, &arc, &middle);
    // Where the loop bends, one edge less shows: the two edges that are left at the merged point would each
    // span half as much again. They may not turn against each other by more than 30 degrees, which keeps a
    // ring of fewer than 18 edges as it is.
    const double reach = 1.5 * (a - b).length(), length = curve.length();
    double before = arc - reach, after = arc + reach;
    if (curve.closed()) {
        if (2.0 * reach >= length)
            return false;
        before = before < 0.0 ? before + length : before;
        after = after >= length ? after - length : after;
    } else {
        before = std::max(0.0, before);
        after = std::min(length, after);
    }
    const Vector3 incoming = middle - curve.pointAt(before), outgoing = curve.pointAt(after) - middle;
    const double scale = incoming.length() * outgoing.length();
    if (scale > 0.0 && Vector3::dotProduct(incoming, outgoing) < std::cos(30.0 * M_PI / 180.0) * scale)
        return false;
    *position = middle;
    return true;
}

void QuadExtractor::extractEdges(const std::set<std::pair<size_t, size_t>>& connections,
    std::unordered_map<size_t, std::unordered_set<size_t>>* edgeConnectMap)
{
    auto& graph = *edgeConnectMap;
    for (const auto& it : connections) {
        graph[it.first].insert(it.second);
        graph[it.second].insert(it.first);
    }
    simplifyGraph(graph);
}

// RetoPro (review round two, finding HC2-1): the convex corners of an open boundary stay points of the quad mesh. A
// cross point on a corner of the working mesh's boundary has only its two rim edges in the graph, so simplifyGraph()
// took it for a point in the middle of a line and dissolved it. The corner quad became a triangle, the clean-up
// merged it away, and every convex corner of an open sheet was cut off by about one quad; with symmetry a rim got a
// notch one quad deep where it meets the cut. The cross points on such corners are collected here, before the graph
// is made. A corner is a boundary vertex
// - at which the rim turns by more than about 45 degrees between the stretch of one quad edge before it and the one
//   after it (over that length the teeth of a jagged rim are no corners), on a rim that is longer than the outline
//   of one quad (the working mesh of the bracket of the stress corpus has holes of three and four edges, a quad
//   and a half round),
// - with the surface inside the turn (the end of a slit and a corner that points into the sheet are none: kept,
//   they left the button holes of the stress corpus' shirt open and gave its damaged mesh more boundary edges),
// - and not with both of its rim edges in the cut plane: the outline of the cut is no outline of the model, and its
//   corners lie on creases of the whole (kept, the bracket of the stress corpus with strokes and symmetry got two
//   holes of 26 edges at the plane).
void QuadExtractor::collectRimCorners(const std::vector<Vector3>& crossPoints)
{
    m_cornerNodes.clear();
    if (nullptr == m_vertices || nullptr == m_triangles || nullptr == m_triangleUvs || crossPoints.empty()
        || m_triangleUvs->size() != m_triangles->size())
        return;
    std::vector<std::pair<uint64_t, uint64_t>> edges;
    edges.reserve(3 * m_triangles->size());
    double area = 0.0, coverArea = 0.0, edgeSum = 0.0;
    for (size_t index = 0; index < m_triangles->size(); ++index) {
        const auto& triangle = (*m_triangles)[index];
        const auto& uv = (*m_triangleUvs)[index];
        if (3 != triangle.size() || 3 != uv.size())
            return;
        for (size_t i = 0; i < 3; ++i) {
            const size_t a = triangle[i], b = triangle[(i + 1) % 3];
            edges.push_back({ EdgeSet::key(a, b), ((uint64_t)a << 32) | (uint64_t)b });
            edgeSum += ((*m_vertices)[a] - (*m_vertices)[b]).length();
        }
        area += 0.5 * Vector3::crossProduct((*m_vertices)[triangle[1]] - (*m_vertices)[triangle[0]],
                          (*m_vertices)[triangle[2]] - (*m_vertices)[triangle[0]]).length();
        coverArea += 0.5 * std::fabs((uv[1].x() - uv[0].x()) * (uv[2].y() - uv[0].y()) - (uv[2].x() - uv[0].x()) * (uv[1].y() - uv[0].y()));
    }
    std::sort(edges.begin(), edges.end());
    std::unordered_map<size_t, std::vector<size_t>> rim; // a boundary vertex and the other ends of its boundary edges
    for (size_t i = 0; i < edges.size();) {
        size_t j = i + 1;
        while (j < edges.size() && edges[j].first == edges[i].first)
            ++j;
        if (1 == j - i) {
            const size_t a = (size_t)(edges[i].second >> 32), b = (size_t)(edges[i].second & 0xffffffffu);
            rim[a].push_back(b);
            rim[b].push_back(a);
        }
        i = j;
    }
    // One square of the cover is one quad, so this is the edge of a quad.
    if (rim.empty() || !(area > 0.0) || !(coverArea > 0.0) || !std::isfinite(coverArea))
        return;
    const double quadEdge = std::sqrt(area / coverArea);
    const Vector3 cutNormal = m_hasCutPlane ? Vector3(m_cutPlane[0], m_cutPlane[1], m_cutPlane[2]) : Vector3();
    const double cutLength = cutNormal.length();
    const double cutTolerance = 1e-3 * (edgeSum / (double)(3 * m_triangles->size())) * cutLength; // as prepareRules has it
    const auto inCut = [&](size_t vertex) {
        return cutLength > 0.0 && std::fabs(Vector3::dotProduct(cutNormal, (*m_vertices)[vertex]) - m_cutPlane[3]) <= cutTolerance;
    };
    // The point of the rim one quad edge from the corner, on the side of `toward`. False when the rim comes back to
    // the corner within four quad edges: the outline of a single quad is that long, and a smaller hole or scrap of
    // the working mesh has no corners to keep.
    const auto reached = [&](size_t corner, size_t toward, Vector3* point) {
        size_t previous = corner, current = toward;
        double length = ((*m_vertices)[toward] - (*m_vertices)[corner]).length();
        bool taken = false;
        for (size_t steps = 0; length < 4.0 * quadEdge && steps < rim.size(); ++steps) {
            if (!taken && length >= quadEdge) {
                *point = (*m_vertices)[current];
                taken = true;
            }
            const auto found = rim.find(current);
            if (rim.end() == found || 2 != found->second.size())
                break;
            const size_t next = found->second[0] == previous ? found->second[1] : found->second[0];
            if (next == corner)
                return false;
            length += ((*m_vertices)[next] - (*m_vertices)[current]).length();
            previous = current;
            current = next;
        }
        if (!taken)
            *point = (*m_vertices)[current];
        return true;
    };
    // The vertices where the rim turns.
    std::unordered_map<size_t, size_t> candidateOf; // only looked up
    std::vector<size_t> candidates;
    for (const auto& it : rim) {
        if (2 != it.second.size() || it.second[0] == it.second[1])
            continue;
        const Vector3& position = (*m_vertices)[it.first];
        // Cheap test first: without a turn at the vertex itself there is no corner here.
        const Vector3 before = (position - (*m_vertices)[it.second[0]]).normalized();
        const Vector3 after = ((*m_vertices)[it.second[1]] - position).normalized();
        if (Vector3::dotProduct(before, after) > 0.7)
            continue;
        if (inCut(it.first) && inCut(it.second[0]) && inCut(it.second[1]))
            continue;
        Vector3 first, second;
        if (!reached(it.first, it.second[0], &first) || !reached(it.first, it.second[1], &second))
            continue;
        if (Vector3::dotProduct((first - position).normalized(), (second - position).normalized()) < -0.7)
            continue;
        candidateOf.insert({ it.first, candidates.size() });
        candidates.push_back(it.first);
    }
    if (candidates.empty())
        return;
    // The surface inside the turn: the angles of the triangles at the vertex make less than a straight rim would
    // have. (The end of a slit has a full turn of surface around it, a corner that points into the sheet three
    // quarters.) Seven eighths of a straight angle, so that a corner of 45 degrees still counts.
    std::vector<double> angle(candidates.size(), 0.0);
    for (const auto& triangle : *m_triangles)
        for (size_t i = 0; i < 3; ++i) {
            const auto found = candidateOf.find(triangle[i]);
            if (candidateOf.end() == found)
                continue;
            const Vector3& position = (*m_vertices)[triangle[i]];
            const Vector3 one = ((*m_vertices)[triangle[(i + 1) % 3]] - position).normalized();
            const Vector3 other = ((*m_vertices)[triangle[(i + 2) % 3]] - position).normalized();
            angle[found->second] += std::acos(std::max(-1.0, std::min(1.0, Vector3::dotProduct(one, other))));
        }
    std::set<PositionKey> corners;
    for (size_t i = 0; i < candidates.size(); ++i)
        if (angle[i] < 0.875 * M_PI)
            corners.insert(PositionKey((*m_vertices)[candidates[i]]));
    if (corners.empty())
        return;
    for (size_t i = 0; i < crossPoints.size(); ++i)
        if (corners.end() != corners.find(PositionKey(crossPoints[i])))
            m_cornerNodes.insert(i);
    ENGINE_LOG << "Convex corners of the boundary: " << corners.size() << ", with a cross point: " << m_cornerNodes.size() << std::endl;
}

void QuadExtractor::simplifyGraph(std::unordered_map<size_t, std::unordered_set<size_t>>& graph)
{
    for (;;) {
        std::unordered_map<size_t, std::pair<size_t, size_t>> delayPairs;
        for (auto it = graph.begin(); it != graph.end();) {
            // A corner of the boundary is no point in the middle of a line (collectRimCorners).
            if (it->second.size() != 2 || m_cornerNodes.end() != m_cornerNodes.find(it->first)) {
                ++it;
                continue;
            }
            size_t firstNeighbor, secondNeighbor;
            auto neighborIt = it->second.begin();
            firstNeighbor = *neighborIt++;
            secondNeighbor = *neighborIt++;
            if (delayPairs.end() != delayPairs.find(firstNeighbor) || delayPairs.end() != delayPairs.find(secondNeighbor)) {
                ++it;
                continue;
            }
            delayPairs.insert({ it->first, { firstNeighbor, secondNeighbor } });
            it = graph.erase(it);
        }
        if (delayPairs.empty())
            break;
        for (const auto& it : delayPairs) {
            graph[it.second.first].erase(it.first);
            graph[it.second.first].insert(it.second.second);
            graph[it.second.second].erase(it.first);
            graph[it.second.second].insert(it.second.first);
        }
    }
}

bool QuadExtractor::removeSingleEndpoints(std::vector<Vector3>* crossPoints,
    std::unordered_map<size_t, std::unordered_set<size_t>>* edgeConnectMap)
{
    bool removed = false;
    std::unordered_map<size_t, std::unordered_set<size_t>>& graph = *edgeConnectMap;
    std::vector<size_t> endpoints;
    for (auto it = graph.begin(); it != graph.end(); ++it) {
        if (it->second.size() != 1)
            continue;
        endpoints.push_back(it->first);
    }
    for (const auto& endpoint : endpoints) {
        size_t loopIndex = endpoint;
        for (;;) {
            auto findEndpoint = graph.find(loopIndex);
            if (findEndpoint == graph.end())
                break;
            if (findEndpoint->second.size() != 1)
                break;
            size_t neighbor = *findEndpoint->second.begin();
            graph.erase(loopIndex);
            removed = true;
            auto findNeighbor = graph.find(neighbor);
            if (findNeighbor == graph.end())
                break;
            findNeighbor->second.erase(loopIndex);
            loopIndex = neighbor;
        }
    }
    return removed;
}

bool QuadExtractor::collapseTriangles(std::vector<Vector3>* crossPoints,
    std::unordered_map<size_t, std::unordered_set<size_t>>* edgeConnectMap)
{
    auto& graph = *edgeConnectMap;

    std::set<std::tuple<size_t, size_t, size_t>> triangles;
    for (const auto& level0It : graph) {
        const auto& level0 = level0It.first;
        for (const auto& level1 : level0It.second) {
            auto findLevel2 = graph.find(level1);
            if (findLevel2 == graph.end())
                continue;
            for (const auto& level2 : findLevel2->second) {
                if (level0 == level2)
                    continue;
                auto findLevel3 = graph.find(level2);
                if (findLevel3 == graph.end())
                    continue;
                if (findLevel3->second.end() == findLevel3->second.find(level0))
                    continue;
                std::vector<size_t> sorted = { level0, level1, level2 };
                std::sort(sorted.begin(), sorted.end());
                triangles.insert(std::make_tuple(sorted[0], sorted[1], sorted[2]));
            }
        }
    }

    if (triangles.empty())
        return false;

    // Collapse one edge per triangle, the shortest one. Merging every connected
    // triangle into a single point instead would drag all of their neighbors onto
    // that point and leave a star of slivers behind it
    bool collapsed = false;
    for (const auto& triangle : triangles) {
        const size_t corners[3] = { std::get<0>(triangle), std::get<1>(triangle), std::get<2>(triangle) };
        std::pair<size_t, size_t> shortestEdge;
        double shortestLength = std::numeric_limits<double>::max();
        bool stillATriangle = true;
        for (size_t i = 0; i < 3; ++i) {
            size_t j = (i + 1) % 3;
            auto findCorner = graph.find(corners[i]);
            if (findCorner == graph.end() || findCorner->second.end() == findCorner->second.find(corners[j])) {
                stillATriangle = false;
                break;
            }
            double length = ((*crossPoints)[corners[i]] - (*crossPoints)[corners[j]]).length();
            if (length < shortestLength) {
                shortestLength = length;
                shortestEdge = { corners[i], corners[j] };
            }
        }
        // An earlier collapse may have already taken this one apart
        if (!stillATriangle)
            continue;
        collapseEdge(crossPoints, edgeConnectMap, shortestEdge);
        collapsed = true;
    }

    return collapsed;
}

bool QuadExtractor::collapseShortEdges(std::vector<Vector3>* crossPoints,
    std::unordered_map<size_t, std::unordered_set<size_t>>* edgeConnectMap)
{
    double totalLength = 0.0;
    size_t edgeCount = 0;
    std::map<std::pair<size_t, size_t>, double> edgeLengths;
    for (const auto& it : *edgeConnectMap) {
        for (const auto& neighbor : it.second) {
            if (edgeLengths.end() != edgeLengths.find({ neighbor, it.first }))
                continue;
            double edgeLength = ((*crossPoints)[it.first] - (*crossPoints)[neighbor]).length();
            totalLength += edgeLength;
            edgeLengths.insert({ { it.first, neighbor }, edgeLength });
            ++edgeCount;
        }
    }
    if (0 == edgeCount)
        return false;
    double averageEdgeLength = totalLength / edgeCount;
    double collapsedLength = averageEdgeLength * 0.01;
    bool collapsed = false;
    for (const auto& it : edgeLengths) {
        if (it.second > collapsedLength)
            continue;
        collapseEdge(crossPoints, edgeConnectMap, it.first);
        collapsed = true;
    }
    return collapsed;
}

void QuadExtractor::collapseEdge(std::vector<Vector3>* crossPoints,
    std::unordered_map<size_t, std::unordered_set<size_t>>* edgeConnectMap,
    const std::pair<size_t, size_t>& edge)
{
    auto findSecondNeighbors = edgeConnectMap->find(edge.second);
    if (findSecondNeighbors == edgeConnectMap->end())
        return;
    auto findFirstNeighbors = edgeConnectMap->find(edge.first);
    if (findFirstNeighbors == edgeConnectMap->end())
        return;
    if (findSecondNeighbors->second.end() == findSecondNeighbors->second.find(edge.first))
        return;
    if (findFirstNeighbors->second.end() == findFirstNeighbors->second.find(edge.second))
        return;
    auto firstNeighbors = findFirstNeighbors->second;
    const bool firstCorner = m_cornerNodes.end() != m_cornerNodes.find(edge.first);
    if (firstCorner || m_cornerNodes.end() != m_cornerNodes.find(edge.second)) {
        // A convex corner of the boundary stays where it is, and the point that is left is the corner
        // (collectRimCorners). Moved to the middle, the corners of a flat sheet at 300 quads lay 0.23 edges off.
        if (firstCorner && m_cornerNodes.end() == m_cornerNodes.find(edge.second))
            (*crossPoints)[edge.second] = (*crossPoints)[edge.first];
        m_cornerNodes.insert(edge.second);
    } else if (m_heldGrid.empty()) {
        (*crossPoints)[edge.second] = ((*crossPoints)[edge.first] + (*crossPoints)[edge.second]) * 0.5;
    } else {
        // A point on an embedded loop does not leave it: the other point comes to it. Two points of one loop
        // meet on the loop.
        const int firstCurve = heldCurveAt((*crossPoints)[edge.first]), secondCurve = heldCurveAt((*crossPoints)[edge.second]);
        if (-1 == firstCurve && -1 == secondCurve) {
            (*crossPoints)[edge.second] = ((*crossPoints)[edge.first] + (*crossPoints)[edge.second]) * 0.5;
        } else if (-1 == secondCurve || (-2 == firstCurve && -2 != secondCurve)) {
            (*crossPoints)[edge.second] = (*crossPoints)[edge.first];
        } else if (-1 != firstCurve && firstCurve == secondCurve && firstCurve >= 0) {
            Vector3 middle = ((*crossPoints)[edge.first] + (*crossPoints)[edge.second]) * 0.5;
            m_heldGrid.curve((size_t)firstCurve).closest(middle, nullptr, &middle);
            (*crossPoints)[edge.second] = middle;
        }
        // Otherwise the second point is on a loop, or on a crossing of two, and stays where it is.
    }
    for (const auto& neighbor : firstNeighbors) {
        if (neighbor == edge.second)
            continue;
        (*edgeConnectMap)[edge.second].insert(neighbor);
        (*edgeConnectMap)[neighbor].insert(edge.second);
        (*edgeConnectMap)[neighbor].erase(edge.first);
    }
    (*edgeConnectMap).erase(edge.first);
    (*edgeConnectMap)[edge.second].erase(edge.first);
    if ((*edgeConnectMap)[edge.second].empty())
        (*edgeConnectMap).erase(edge.second);
}

void QuadExtractor::extractMesh(std::vector<Vector3>& points,
    const std::vector<size_t>& pointSourceTriangles,
    std::unordered_map<size_t, std::unordered_set<size_t>>& edgeConnectMap,
    std::vector<std::vector<size_t>>* quads)
{
    std::unordered_map<size_t, Vector3> triangleNormals;
    for (size_t pointIndex = 0; pointIndex < pointSourceTriangles.size(); ++pointIndex) {
        const auto& it = pointSourceTriangles[pointIndex];
        const auto& triangleVertices = (*m_triangles)[it];
        auto triangleNormal = Vector3::normal((*m_vertices)[triangleVertices[0]],
            (*m_vertices)[triangleVertices[1]],
            (*m_vertices)[triangleVertices[2]]);
        triangleNormals.insert({ pointIndex, triangleNormal });
    }

    auto calculateFaceNormal = [&](const std::vector<size_t>& corners) {
        Vector3 center;
        for (size_t i = 0; i < corners.size(); ++i) {
            center += points[corners[i]];
        }
        center /= corners.size();
        Vector3 normals;
        for (size_t i = 0; i < corners.size(); ++i) {
            normals += Vector3::normal(points[corners[(i + 0) % corners.size()]],
                points[corners[(i + 1) % corners.size()]],
                center);
        }
        return normals.normalized();
    };

    auto calculateSide = [&](const std::vector<size_t>& corners) {
        auto ringNormal = calculateFaceNormal(corners);
        Vector3 originalNormal;
        for (const auto& it : corners)
            originalNormal += triangleNormals[it];
        auto dot = Vector3::dotProduct(ringNormal, originalNormal.normalized());
        const double dotThreshold = 0.259; // > 75 or < 105 degrees
        if (dot > dotThreshold)
            return (int)1;
        else if (dot < -dotThreshold)
            return (int)-1;
        return (int)0;
    };

    std::set<std::tuple<size_t, size_t, size_t>> corners;
    auto& halfEdges = m_halfEdges;
    auto isConerUsed = [&](size_t previous, size_t current, size_t next) {
        if (corners.end() != corners.find(std::make_tuple(previous, current, next)))
            return true;
        if (corners.end() != corners.find(std::make_tuple(next, current, previous)))
            return true;
        return false;
    };
    auto isFaceCornerExist = [&](const std::vector<size_t>& vertices) {
        for (size_t i = 0; i < vertices.size(); ++i) {
            size_t j = (i + 1) % vertices.size();
            size_t k = (i + 2) % vertices.size();
            if (isConerUsed(vertices[i], vertices[j], vertices[k]))
                return true;
        }
        return false;
    };
    auto addFaceCorners = [&](const std::vector<size_t>& vertices) {
        for (size_t i = 0; i < vertices.size(); ++i) {
            size_t j = (i + 1) % vertices.size();
            size_t k = (i + 2) % vertices.size();
            corners.insert(std::make_tuple(vertices[i], vertices[j], vertices[k]));
            corners.insert(std::make_tuple(vertices[k], vertices[j], vertices[i]));
        }
    };
    auto isFaceHalfEdgeExist = [&](const std::vector<size_t>& vertices) {
        for (size_t i = 0; i < vertices.size(); ++i) {
            size_t j = (i + 1) % vertices.size();
            if (halfEdges.end() != halfEdges.find({ vertices[i], vertices[j] }))
                return true;
        }
        return false;
    };
    auto addFaceHalfEdges = [&](const std::vector<size_t>& vertices) {
        for (size_t i = 0; i < vertices.size(); ++i) {
            size_t j = (i + 1) % vertices.size();
            halfEdges.insert({ vertices[i], vertices[j] });
        }
    };

    size_t triangleRound = 4;
    for (size_t round = 0; round < 5; ++round) {
        for (const auto& level0It : edgeConnectMap) {
            const auto& level0 = level0It.first;
            auto findLevel1 = edgeConnectMap.find(level0);
            if (findLevel1 == edgeConnectMap.end())
                continue;
            const auto& triangleVertices = (*m_triangles)[pointSourceTriangles[level0]];
            auto triangleNormal = Vector3::normal((*m_vertices)[triangleVertices[0]],
                (*m_vertices)[triangleVertices[1]],
                (*m_vertices)[triangleVertices[2]]);
            for (const auto& level1 : findLevel1->second) {
                auto findLevel2 = edgeConnectMap.find(level1);
                if (findLevel2 == edgeConnectMap.end())
                    continue;
                if (halfEdges.find({ level0, level1 }) != halfEdges.end() && halfEdges.find({ level1, level0 }) != halfEdges.end())
                    continue;
                for (const auto& level2 : findLevel2->second) {
                    if (level0 == level2)
                        continue;
                    auto findLevel3 = edgeConnectMap.find(level2);
                    if (findLevel3 == edgeConnectMap.end())
                        continue;
                    if (halfEdges.find({ level1, level2 }) != halfEdges.end() && halfEdges.find({ level2, level1 }) != halfEdges.end())
                        continue;
                    for (const auto& level3 : findLevel3->second) {
                        if (level0 == level3) {
                            if (triangleRound == round) {
                                if (!isFaceCornerExist({ level0, level1, level2 })) {
                                    auto side = calculateSide({ level0, level1, level2 });
                                    if (side > 0) {
                                        if (!isFaceHalfEdgeExist({ level0, level1, level2 })) {
                                            quads->push_back({ level0, level1, level2 });
                                            addFaceCorners({ level0, level1, level2 });
                                            addFaceHalfEdges({ level0, level1, level2 });
                                        }
                                    } else if (side < 0) {
                                        if (!isFaceHalfEdgeExist({ level2, level1, level0 })) {
                                            quads->push_back({ level2, level1, level0 });
                                            addFaceCorners({ level2, level1, level0 });
                                            addFaceHalfEdges({ level2, level1, level0 });
                                        }
                                    }
                                }
                                break;
                            }
                        } else {
                            if (triangleRound == round)
                                break;
                        }
                        if (level1 == level3 || level0 == level3)
                            continue;
                        auto findLevel4 = edgeConnectMap.find(level3);
                        if (findLevel4 == edgeConnectMap.end())
                            continue;
                        if (halfEdges.find({ level2, level3 }) != halfEdges.end() && halfEdges.find({ level3, level2 }) != halfEdges.end())
                            continue;
                        for (const auto& level4 : findLevel4->second) {
                            if (level0 != level4) {
                                if (level2 == level4 || level1 == level4)
                                    continue;
                                if (round < 1)
                                    continue;
                                auto findLevel5 = edgeConnectMap.find(level4);
                                if (findLevel5 == edgeConnectMap.end())
                                    continue;
                                if (halfEdges.find({ level3, level4 }) != halfEdges.end() && halfEdges.find({ level4, level3 }) != halfEdges.end())
                                    continue;
                                for (const auto& level5 : findLevel5->second) {
                                    if (level0 != level5) {
                                        if (level3 == level5 || level2 == level5 || level1 == level5)
                                            continue;
                                        if (round < 2)
                                            continue;
                                        auto findLevel6 = edgeConnectMap.find(level5);
                                        if (findLevel6 == edgeConnectMap.end())
                                            continue;
                                        if (halfEdges.find({ level4, level5 }) != halfEdges.end() && halfEdges.find({ level5, level4 }) != halfEdges.end())
                                            continue;
                                        for (const auto& level6 : findLevel6->second) {
                                            if (level0 != level6) {
                                                if (level4 == level6 || level3 == level6 || level2 == level6 || level1 == level6)
                                                    continue;
                                                if (round < 3)
                                                    continue;
                                                auto findLevel7 = edgeConnectMap.find(level6);
                                                if (findLevel7 == edgeConnectMap.end())
                                                    continue;
                                                if (halfEdges.find({ level5, level6 }) != halfEdges.end() && halfEdges.find({ level6, level5 }) != halfEdges.end())
                                                    continue;
                                                for (const auto& level7 : findLevel7->second) {
                                                    if (level0 != level7)
                                                        continue;
                                                    if (3 != round)
                                                        break;
                                                    if (!isFaceCornerExist({ level0, level1, level2, level3, level4, level5, level6 })) {
                                                        auto side = calculateSide({ level0, level1, level2, level3, level4, level5, level6 });
                                                        if (side > 0) {
                                                            if (!isFaceHalfEdgeExist({ level0, level1, level2, level3, level4, level5, level6 })) {
                                                                quads->push_back({ level0, level1, level2, level3, level4, level5, level6 });
                                                                addFaceCorners({ level0, level1, level2, level3, level4, level5, level6 });
                                                                addFaceHalfEdges({ level0, level1, level2, level3, level4, level5, level6 });
                                                            }
                                                        } else if (side < 0) {
                                                            if (!isFaceHalfEdgeExist({ level6, level5, level4, level3, level2, level1, level0 })) {
                                                                quads->push_back({ level6, level5, level4, level3, level2, level1, level0 });
                                                                addFaceCorners({ level6, level5, level4, level3, level2, level1, level0 });
                                                                addFaceHalfEdges({ level6, level5, level4, level3, level2, level1, level0 });
                                                            }
                                                        }
                                                    }
                                                    break;
                                                }
                                                continue;
                                            }
                                            if (2 != round)
                                                break;
                                            if (!isFaceCornerExist({ level0, level1, level2, level3, level4, level5 })) {
                                                auto side = calculateSide({ level0, level1, level2, level3, level4, level5 });
                                                if (side > 0) {
                                                    if (!isFaceHalfEdgeExist({ level0, level1, level2, level3, level4, level5 })) {
                                                        quads->push_back({ level0, level1, level2, level3, level4, level5 });
                                                        addFaceCorners({ level0, level1, level2, level3, level4, level5 });
                                                        addFaceHalfEdges({ level0, level1, level2, level3, level4, level5 });
                                                    }
                                                } else if (side < 0) {
                                                    if (!isFaceHalfEdgeExist({ level5, level4, level3, level2, level1, level0 })) {
                                                        quads->push_back({ level5, level4, level3, level2, level1, level0 });
                                                        addFaceCorners({ level5, level4, level3, level2, level1, level0 });
                                                        addFaceHalfEdges({ level5, level4, level3, level2, level1, level0 });
                                                    }
                                                }
                                            }
                                            break;
                                        }
                                        continue;
                                    }
                                    if (1 != round)
                                        break;
                                    if (!isFaceCornerExist({ level0, level1, level2, level3, level4 })) {
                                        auto side = calculateSide({ level0, level1, level2, level3, level4 });
                                        if (side > 0) {
                                            if (!isFaceHalfEdgeExist({ level0, level1, level2, level3, level4 })) {
                                                quads->push_back({ level0, level1, level2, level3, level4 });
                                                addFaceCorners({ level0, level1, level2, level3, level4 });
                                                addFaceHalfEdges({ level0, level1, level2, level3, level4 });
                                            }
                                        } else if (side < 0) {
                                            if (!isFaceHalfEdgeExist({ level4, level3, level2, level1, level0 })) {
                                                quads->push_back({ level4, level3, level2, level1, level0 });
                                                addFaceCorners({ level4, level3, level2, level1, level0 });
                                                addFaceHalfEdges({ level4, level3, level2, level1, level0 });
                                            }
                                        }
                                    }
                                    break;
                                }
                                continue;
                            }
                            if (0 != round)
                                break;
                            if (!isFaceCornerExist({ level0, level1, level2, level3 })) {
                                auto side = calculateSide({ level0, level1, level2, level3 });
                                if (side > 0) {
                                    if (!isFaceHalfEdgeExist({ level0, level1, level2, level3 })) {
                                        quads->push_back({ level0, level1, level2, level3 });
                                        addFaceCorners({ level0, level1, level2, level3 });
                                        addFaceHalfEdges({ level0, level1, level2, level3 });
                                    }
                                } else if (side < 0) {
                                    if (!isFaceHalfEdgeExist({ level3, level2, level1, level0 })) {
                                        quads->push_back({ level3, level2, level1, level0 });
                                        addFaceCorners({ level3, level2, level1, level0 });
                                        addFaceHalfEdges({ level3, level2, level1, level0 });
                                    }
                                }
                            }
                            break;
                        }
                    }
                }
            }
        }
    }

    m_remeshedVertices = points;
}

void QuadExtractor::extractConnections(std::vector<Vector3>* crossPoints,
    std::vector<size_t>* sourceTriangles,
    std::set<std::pair<size_t, size_t>>* connections)
{
    std::map<PositionKey, size_t> crossPointMap;

    m_connectionInfos.clear();
    m_addedConnections.clear();

    auto addCrossPoint = [&](const Vector3& position3, size_t triangleIndex) {
        auto insertResult = crossPointMap.insert({ position3, crossPoints->size() });
        if (insertResult.second) {
            crossPoints->push_back(position3);
            sourceTriangles->push_back(triangleIndex);
        }
        return insertResult.first->second;
    };
    auto addConnection = [&](size_t fromPointIndex, size_t toPointIndex,
                             size_t triangleIndex, int coordIndex, int integer) {
        if (fromPointIndex == toPointIndex)
            return;
        connections->insert({ fromPointIndex, toPointIndex });
        m_connectionInfos.insert({ { std::min(fromPointIndex, toPointIndex),
                                       std::max(fromPointIndex, toPointIndex) },
            ConnectionInfo { triangleIndex, coordIndex, integer } });
    };

    struct CrossPoint {
        Vector3 position3;
        Vector2 position2;
        int integer;
    };

    for (size_t triangleIndex = 0; triangleIndex < m_triangles->size(); ++triangleIndex) {
        //ENGINE_LOG << "Extract connections for triangle:" << triangleIndex << "..." << std::endl;

        const auto& cornerUvs = (*m_triangleUvs)[triangleIndex];
        const auto& cornerIndices = (*m_triangles)[triangleIndex];

        // Extract intersections of isolines with edges
        std::map<int, std::vector<std::vector<CrossPoint>>> lines[2];
        bool edgeCollapsed[2][3] = { { false, false, false },
            { false, false, false } };
        for (size_t i = 0; i < 2; ++i) {
            for (size_t j = 0; j < 3; ++j) {
                size_t k = (j + 1) % 3;
                const auto& current = cornerUvs[j];
                const auto& next = cornerUvs[k];
                if ((Double::isZero((double)(int)current[i] - current[i]) && Double::isZero(current[i] - next[i]))) {
                    int integer = (int)current[i];
                    edgeCollapsed[i][j] = true;
                    CrossPoint fromPoint;
                    fromPoint.position3 = (*m_vertices)[cornerIndices[j]];
                    fromPoint.position2 = cornerUvs[j];
                    fromPoint.integer = integer;
                    CrossPoint toPoint;
                    toPoint.position3 = (*m_vertices)[cornerIndices[k]];
                    toPoint.position2 = cornerUvs[k];
                    toPoint.integer = integer;
                    lines[i][integer].push_back({ fromPoint, toPoint });
                }
            }
            std::map<int, std::vector<CrossPoint>> points;
            for (size_t j = 0; j < 3; ++j) {
                size_t k = (j + 1) % 3;
                const auto& current = cornerUvs[j];
                const auto& next = cornerUvs[k];
                double distance = std::abs(current[i] - next[i]);
                if ((int)current[i] != (int)next[i] || (current[i] > 0) != (next[i] > 0)) {
                    int lowInteger, highInteger;
                    double fromPosition;
                    double toPosition;
                    size_t fromIndex, toIndex;
                    if (current[i] < next[i]) {
                        lowInteger = (int)current[i];
                        highInteger = (int)next[i];
                        fromPosition = current[i];
                        toPosition = next[i];
                        fromIndex = j;
                        toIndex = k;
                    } else {
                        lowInteger = (int)next[i];
                        highInteger = (int)current[i];
                        fromPosition = next[i];
                        toPosition = current[i];
                        fromIndex = k;
                        toIndex = j;
                    }
                    for (int integer = lowInteger; integer <= highInteger; ++integer) {
                        double ratio = (integer - fromPosition) / distance;
                        if (ratio < 0 || ratio > 1)
                            continue;
                        if (Double::isZero(ratio) || Double::isZero(ratio - 1.0)) {
                            if (edgeCollapsed[i][j])
                                continue;
                        }
                        CrossPoint point;
                        point.position3 = (*m_vertices)[cornerIndices[fromIndex]] * (1 - ratio) + (*m_vertices)[cornerIndices[toIndex]] * ratio;
                        point.position2 = cornerUvs[fromIndex] * (1 - ratio) + cornerUvs[toIndex] * ratio;
                        point.integer = integer;
                        points[integer].push_back(point);
                    }
                }
            }
            for (const auto& it : points) {
                for (size_t pointIndex = 0; pointIndex < it.second.size(); ++pointIndex) {
                    size_t nextPointIndex = (pointIndex + 1) % it.second.size();
                    const auto& point = it.second[pointIndex];
                    const auto& nextPoint = it.second[nextPointIndex];
                    lines[i][it.first].push_back({ point, nextPoint });
                }
            }
        }

        //ENGINE_LOG << "Segment lines by isolines for triangle:" << triangleIndex << "..." << std::endl;

        // Segment lines by isolines
        for (size_t i = 0; i < 2; ++i) {
            size_t j = (i + 1) % 2;
            for (const auto& targetIt : lines[i]) {
                for (const auto& target : targetIt.second) {
                    std::vector<std::vector<CrossPoint>> segments = { target };
                    for (const auto& splitIt : lines[j]) {
                        const auto& split = splitIt.second.begin();
                        const auto& coordIndex = j;
                        double segmentPosition = split[0][0].position2[coordIndex];
                        for (int segmentIndex = (int)segments.size() - 1; segmentIndex >= 0; --segmentIndex) {
                            auto& segment = segments[segmentIndex];
                            double fromPosition;
                            double toPosition;
                            size_t fromIndex;
                            size_t toIndex;
                            const auto& uv0 = segment[0].position2;
                            const auto& uv1 = segment[1].position2;
                            double distance = std::abs(uv0[coordIndex] - uv1[coordIndex]);
                            if (Double::isZero(distance))
                                continue;
                            if (uv0[coordIndex] < uv1[coordIndex]) {
                                fromPosition = uv0[coordIndex];
                                toPosition = uv1[coordIndex];
                                fromIndex = 0;
                                toIndex = 1;
                            } else {
                                fromPosition = uv1[coordIndex];
                                toPosition = uv0[coordIndex];
                                fromIndex = 1;
                                toIndex = 0;
                            }
                            if (segmentPosition < fromPosition || segmentPosition > toPosition)
                                continue;
                            double ratio = (segmentPosition - fromPosition) / distance;
                            //ENGINE_LOG << "Split at ratio:" << ratio << std::endl;
                            Vector3 position3 = segment[fromIndex].position3 * (1 - ratio) + segment[toIndex].position3 * ratio;
                            Vector2 position2 = segment[fromIndex].position2 * (1 - ratio) + segment[toIndex].position2 * ratio;
                            int integer = segment[toIndex].integer;
                            CrossPoint newFromPoint;
                            newFromPoint.position3 = position3;
                            newFromPoint.position2 = position2;
                            newFromPoint.integer = integer;
                            CrossPoint newToPoint = segment[toIndex];
                            segment[toIndex] = newFromPoint;
                            segments.push_back({ newFromPoint, newToPoint });
                        }
                    }
                    for (const auto& segment : segments) {
                        addConnection(addCrossPoint(segment[0].position3, triangleIndex),
                            addCrossPoint(segment[1].position3, triangleIndex),
                            triangleIndex, (int)i, targetIt.first);
                    }
                }
            }
        }
    }
}

void QuadExtractor::holdSingularLines(std::vector<Vector3>* crossPoints,
    std::vector<size_t>* sourceTriangles,
    std::set<std::pair<size_t, size_t>>* connections)
{
    if (nullptr == m_singularVertices || m_singularVertices->empty())
        return;

    const size_t ringCount = 10;
    const size_t maxWalkSteps = 32;
    const double aheadCosineThreshold = std::cos(M_PI * 30.0 / 180.0);
    const double parallelCosineThreshold = 0.9;

    auto makeEdge = [](size_t first, size_t second) {
        return std::make_pair(std::min(first, second), std::max(first, second));
    };

    std::map<PositionKey, size_t> crossPointMap;
    for (size_t i = 0; i < crossPoints->size(); ++i)
        crossPointMap.insert({ (*crossPoints)[i], i });

    std::unordered_map<size_t, std::unordered_set<size_t>> branchesOfPoint;
    for (const auto& connection : *connections) {
        branchesOfPoint[connection.first].insert(connection.second);
        branchesOfPoint[connection.second].insert(connection.first);
    }

    std::unordered_map<size_t, std::vector<size_t>> trianglesAroundVertex;
    for (size_t triangleIndex = 0; triangleIndex < m_triangles->size(); ++triangleIndex) {
        for (const auto& vertexIndex : (*m_triangles)[triangleIndex])
            trianglesAroundVertex[vertexIndex].push_back(triangleIndex);
    }

    struct Crossing {
        Vector3 position;
        std::pair<size_t, size_t> edge;
        size_t triangleIndex;
    };

    size_t addedConnections = 0;

    auto splitAt = [&](const Crossing& crossing) {
        auto findInfo = m_connectionInfos.find(crossing.edge);
        if (findInfo == m_connectionInfos.end())
            return std::numeric_limits<size_t>::max();
        const auto info = findInfo->second;
        auto insertResult = crossPointMap.insert({ PositionKey(crossing.position), crossPoints->size() });
        if (!insertResult.second)
            return insertResult.first->second;
        const size_t newPointIndex = crossPoints->size();
        crossPoints->push_back(crossing.position);
        sourceTriangles->push_back(info.triangleIndex);
        connections->erase({ crossing.edge.first, crossing.edge.second });
        connections->erase({ crossing.edge.second, crossing.edge.first });
        m_connectionInfos.erase(crossing.edge);
        branchesOfPoint[crossing.edge.first].erase(crossing.edge.second);
        branchesOfPoint[crossing.edge.second].erase(crossing.edge.first);
        for (const auto& endpoint : { crossing.edge.first, crossing.edge.second }) {
            connections->insert({ endpoint, newPointIndex });
            m_connectionInfos.insert({ makeEdge(endpoint, newPointIndex), info });
            branchesOfPoint[endpoint].insert(newPointIndex);
            branchesOfPoint[newPointIndex].insert(endpoint);
        }
        return newPointIndex;
    };

    auto addWalkConnection = [&](size_t fromPointIndex, size_t toPointIndex) {
        if (fromPointIndex == toPointIndex)
            return;
        auto edge = makeEdge(fromPointIndex, toPointIndex);
        if (m_connectionInfos.end() != m_connectionInfos.find(edge))
            return;
        connections->insert({ fromPointIndex, toPointIndex });
        ConnectionInfo info;
        info.triangleIndex = (*sourceTriangles)[toPointIndex];
        info.coordIndex = -1;
        info.integer = 0;
        m_connectionInfos.insert({ edge, info });
        m_addedConnections.insert(edge);
        branchesOfPoint[fromPointIndex].insert(toPointIndex);
        branchesOfPoint[toPointIndex].insert(fromPointIndex);
        ++addedConnections;
    };

    size_t starvedCones = 0;
    size_t walkedCones = 0;
    for (const auto& singularVertexIndex : *m_singularVertices) {
        if (singularVertexIndex >= m_vertices->size())
            continue;
        const auto& singularPosition = (*m_vertices)[singularVertexIndex];

        size_t singularPointIndex = std::numeric_limits<size_t>::max();
        {
            auto findCrossPoint = crossPointMap.find(PositionKey(singularPosition));
            if (findCrossPoint == crossPointMap.end())
                continue;
            singularPointIndex = findCrossPoint->second;
        }
        auto findBranches = branchesOfPoint.find(singularPointIndex);
        if (findBranches == branchesOfPoint.end() || 1 != findBranches->second.size())
            continue;
        const size_t comingFromPointIndex = *findBranches->second.begin();
        ++starvedCones;

        std::unordered_set<size_t> neighborTriangles;
        {
            std::unordered_set<size_t> ringVertices = { singularVertexIndex };
            for (size_t ring = 0; ring < ringCount; ++ring) {
                std::unordered_set<size_t> nextRingVertices;
                for (const auto& vertexIndex : ringVertices) {
                    auto findTriangles = trianglesAroundVertex.find(vertexIndex);
                    if (findTriangles == trianglesAroundVertex.end())
                        continue;
                    for (const auto& triangleIndex : findTriangles->second) {
                        neighborTriangles.insert(triangleIndex);
                        for (const auto& corner : (*m_triangles)[triangleIndex])
                            nextRingVertices.insert(corner);
                    }
                }
                ringVertices = std::move(nextRingVertices);
            }
        }
        if (neighborTriangles.empty())
            continue;

        std::map<std::pair<size_t, size_t>, ConnectionInfo> localEdges;
        double totalEdgeLength = 0.0;
        for (const auto& connection : *connections) {
            auto edge = makeEdge(connection.first, connection.second);
            auto findInfo = m_connectionInfos.find(edge);
            if (findInfo == m_connectionInfos.end())
                continue;
            if (neighborTriangles.end() == neighborTriangles.find(findInfo->second.triangleIndex))
                continue;
            if (!localEdges.insert({ edge, findInfo->second }).second)
                continue;
            totalEdgeLength += ((*crossPoints)[edge.first] - (*crossPoints)[edge.second]).length();
        }
        if (localEdges.size() < 3)
            continue;
        const double averageEdgeLength = totalEdgeLength / localEdges.size();
        if (Double::isZero(averageEdgeLength))
            continue;
        const double tolerance = 0.5 * averageEdgeLength;
        const double nearbyRadius = 12.0 * averageEdgeLength;

        Vector3 coneNormal;
        {
            auto findTriangles = trianglesAroundVertex.find(singularVertexIndex);
            if (findTriangles == trianglesAroundVertex.end())
                continue;
            for (const auto& triangleIndex : findTriangles->second) {
                const auto& triangle = (*m_triangles)[triangleIndex];
                coneNormal += Vector3::normal((*m_vertices)[triangle[0]],
                    (*m_vertices)[triangle[1]], (*m_vertices)[triangle[2]]);
            }
            coneNormal = coneNormal.normalized();
            if (coneNormal.isZero())
                continue;
        }
        Vector3 seedTail = (*crossPoints)[comingFromPointIndex];
        {
            int coordIndex = -1;
            int integer = 0;
            auto findInfo = m_connectionInfos.find(makeEdge(singularPointIndex, comingFromPointIndex));
            if (findInfo != m_connectionInfos.end()) {
                coordIndex = findInfo->second.coordIndex;
                integer = findInfo->second.integer;
            }
            size_t previous = singularPointIndex;
            size_t current = comingFromPointIndex;
            for (size_t back = 0; back < maxWalkSteps; ++back) {
                auto findBranches = branchesOfPoint.find(current);
                if (findBranches == branchesOfPoint.end())
                    break;
                if (findBranches->second.size() > 2)
                    break;
                size_t next = std::numeric_limits<size_t>::max();
                for (const auto& neighbor : findBranches->second) {
                    if (neighbor == previous)
                        continue;
                    auto findNextInfo = m_connectionInfos.find(makeEdge(current, neighbor));
                    if (findNextInfo == m_connectionInfos.end())
                        continue;
                    if (coordIndex >= 0
                        && (findNextInfo->second.coordIndex != coordIndex
                            || findNextInfo->second.integer != integer))
                        continue;
                    next = neighbor;
                    break;
                }
                if (std::numeric_limits<size_t>::max() == next)
                    break;
                previous = current;
                current = next;
            }
            seedTail = (*crossPoints)[current];
        }
        Vector3 seedDirection = singularPosition - seedTail;
        seedDirection = (seedDirection - coneNormal * Vector3::dotProduct(seedDirection, coneNormal)).normalized();
        if (seedDirection.isZero())
            continue;

        const std::unordered_set<size_t> behindPoints = { singularPointIndex, comingFromPointIndex };

        auto findNodeAhead = [&](const Vector3& position, const Vector3& direction) {
            size_t nearest = std::numeric_limits<size_t>::max();
            double nearestDistance = nearbyRadius;
            for (const auto& it : localEdges) {
                for (const auto& endpoint : { it.first.first, it.first.second }) {
                    if (behindPoints.end() != behindPoints.find(endpoint))
                        continue;
                    auto findBranches = branchesOfPoint.find(endpoint);
                    if (findBranches == branchesOfPoint.end() || findBranches->second.size() <= 2)
                        continue;
                    Vector3 offset = (*crossPoints)[endpoint] - position;
                    double distance = offset.length();
                    if (Double::isZero(distance) || distance >= nearestDistance)
                        continue;
                    if (Vector3::dotProduct(offset / distance, direction) < aheadCosineThreshold)
                        continue;
                    nearest = endpoint;
                    nearestDistance = distance;
                }
            }
            return nearest;
        };

        auto findCrossing = [&](const Vector3& position, const Vector3& direction,
                                double limitDistance, size_t alsoBlockedPoint,
                                Crossing* crossing) {
            bool found = false;
            double nearestDistance = limitDistance;
            for (const auto& it : localEdges) {
                bool blocked = false;
                for (const auto& endpoint : { it.first.first, it.first.second }) {
                    if (endpoint == alsoBlockedPoint
                        || behindPoints.end() != behindPoints.find(endpoint)) {
                        blocked = true;
                        break;
                    }
                }
                if (blocked)
                    continue;
                const auto& from = (*crossPoints)[it.first.first];
                const auto& to = (*crossPoints)[it.first.second];
                Vector3 edgeVector = to - from;
                if (std::abs(Vector3::dotProduct(direction, edgeVector.normalized())) > parallelCosineThreshold)
                    continue;
                Vector3 offset = from - position;
                double a = Vector3::dotProduct(edgeVector, edgeVector);
                double b = Vector3::dotProduct(direction, edgeVector);
                double c = Vector3::dotProduct(direction, offset);
                double d = Vector3::dotProduct(edgeVector, offset);
                double denominator = a - b * b;
                double edgeRatio = Double::isZero(denominator) ? 0.0 : (b * c - d) / denominator;
                if (edgeRatio < 0.0)
                    edgeRatio = 0.0;
                else if (edgeRatio > 1.0)
                    edgeRatio = 1.0;
                Vector3 pointOnEdge = from + edgeVector * edgeRatio;
                double distance = Vector3::dotProduct(pointOnEdge - position, direction);
                if (distance <= tolerance || distance >= nearestDistance)
                    continue;
                Vector3 pointOnRay = position + direction * distance;
                Vector3 miss = pointOnEdge - pointOnRay;
                const auto& missTriangle = (*m_triangles)[it.second.triangleIndex];
                Vector3 missNormal = Vector3::normal((*m_vertices)[missTriangle[0]],
                    (*m_vertices)[missTriangle[1]], (*m_vertices)[missTriangle[2]]);
                if ((miss - missNormal * Vector3::dotProduct(miss, missNormal)).length() > tolerance)
                    continue;
                *crossing = Crossing { pointOnEdge, it.first, it.second.triangleIndex };
                nearestDistance = distance;
                found = true;
            }
            return found;
        };

        std::vector<Crossing> path;
        size_t nodePointIndex = std::numeric_limits<size_t>::max();
        {
            Vector3 walkPosition = singularPosition;
            Vector3 walkDirection = seedDirection;
            for (size_t step = 0; step < maxWalkSteps; ++step) {
                double limitDistance = std::numeric_limits<double>::max();
                if (std::numeric_limits<size_t>::max() == nodePointIndex)
                    nodePointIndex = findNodeAhead(walkPosition, walkDirection);
                if (std::numeric_limits<size_t>::max() != nodePointIndex) {
                    Vector3 offset = (*crossPoints)[nodePointIndex] - walkPosition;
                    limitDistance = offset.length();
                    walkDirection = offset.normalized();
                }
                Crossing crossing {};
                if (!findCrossing(walkPosition, walkDirection, limitDistance, nodePointIndex,
                        &crossing)) {
                    break;
                }
                path.push_back(crossing);
                walkPosition = crossing.position;
                const auto& triangle = (*m_triangles)[crossing.triangleIndex];
                Vector3 triangleNormal = Vector3::normal((*m_vertices)[triangle[0]],
                    (*m_vertices)[triangle[1]], (*m_vertices)[triangle[2]]);
                Vector3 flattened = walkDirection - triangleNormal * Vector3::dotProduct(walkDirection, triangleNormal);
                if (!flattened.isZero())
                    walkDirection = flattened.normalized();
            }
        }
        if (std::numeric_limits<size_t>::max() == nodePointIndex)
            continue;

        size_t previousPointIndex = singularPointIndex;
        for (const auto& crossing : path) {
            size_t pointIndex = splitAt(crossing);
            if (std::numeric_limits<size_t>::max() == pointIndex)
                continue;
            addWalkConnection(previousPointIndex, pointIndex);
            previousPointIndex = pointIndex;
        }
        addWalkConnection(previousPointIndex, nodePointIndex);
        ++walkedCones;
    }

    ENGINE_LOG << "Hold singular lines walked " << walkedCones << " of " << starvedCones
              << " starved cone(s), added " << addedConnections << " connection(s)" << std::endl;
}

bool QuadExtractor::testPointInTriangle(const std::vector<Vector3>& points,
    const std::vector<size_t>& triangle,
    const std::vector<size_t>& testPoints)
{
    Vector3 triangleNormal = Vector3::normal(points[triangle[0]],
        points[triangle[1]], points[triangle[2]]);
    std::vector<Vector3> pointsIn3d;
    for (const auto& it : triangle)
        pointsIn3d.push_back(points[it]);
    for (const auto& it : testPoints)
        pointsIn3d.push_back(points[it]);
    std::vector<Vector2> pointsIn2d;
    Vector3 origin = (points[triangle[0]] + points[triangle[1]] + points[triangle[2]]) / 3;
    Vector3 axis = (points[triangle[0]] - origin).normalized();
    Vector3::project(pointsIn3d, &pointsIn2d, triangleNormal, axis, origin);
    const Vector2& a = pointsIn2d[0];
    const Vector2& b = pointsIn2d[1];
    const Vector2& c = pointsIn2d[2];
    for (size_t i = 3; i < pointsIn2d.size(); ++i) {
        if (Vector2::isInTriangle(a, b, c, pointsIn2d[i]))
            return true;
    }
    return false;
}

void QuadExtractor::rebuildHalfEdges()
{
    m_halfEdges.clear();
    for (const auto& it : m_remeshedPolygons) {
        for (size_t i = 0; i < it.size(); ++i) {
            size_t j = (i + 1) % it.size();
            m_halfEdges.insert({ it[i], it[j] });
        }
    }
}

// The rim of a loop that stays open (the symmetry cut, or an opening that is kept). These three rules are those of
// the organic core (engine/src/AutoRemesher/quadextractor.cpp), on this core's own data: m_rimGrid holds the
// boundary edges of the working mesh, m_workingEdge its average edge, and staysOpen() is this core's rule for
// openings. The organic core's rule for pockets is not taken over.
//
// A loop that stays open runs along a boundary of the working mesh. Where the extraction lost a face at that
// boundary, the rim of the result has a dent: a few vertices of the next row have become boundary vertices. A
// dent in the symmetry cut leaves a hole after mirroring ("a boundary edge remains at the plane"). It is closed
// here with a row of quads, and the missing vertices are put back on the boundary.
bool QuadExtractor::fillRimDents()
{
    if ((!m_hasCutPlane && !m_keepOpenings) || m_rimGrid.empty() || !(m_workingEdge > 0.0))
        return false;
    bool filled = false;
    rebuildHalfEdges();
    std::vector<std::vector<size_t>> loops;
    searchBoundaries(m_halfEdges, &loops);
    const double deep = 0.5 * m_workingEdge;
    const size_t longestDent = 8;
    for (const auto& loop : loops) {
        const size_t n = loop.size();
        if (n < 6 || !staysOpen(loop))
            continue;
        std::vector<bool> inside(n);
        size_t insideCount = 0;
        for (size_t i = 0; i < n; ++i) {
            inside[i] = !m_rimGrid.closestPoint(m_remeshedVertices[loop[i]], deep, nullptr);
            insideCount += inside[i] ? 1 : 0;
        }
        if (0 == insideCount || 2 * insideCount > n)
            continue;
        size_t start = 0;
        while (inside[start])
            ++start;
        for (size_t step = 0; step < n;) {
            const size_t first = (start + step) % n;
            if (!inside[first]) {
                ++step;
                continue;
            }
            size_t k = 0;
            while (inside[(first + k) % n])
                ++k;
            step += k;
            if (k > longestDent || k + 3 > n)
                continue;
            const size_t a = loop[(first + n - 1) % n], b = loop[(first + k) % n];
            std::vector<size_t> dent(k);
            for (size_t j = 0; j < k; ++j)
                dent[j] = loop[(first + j) % n];
            // `extra` new vertices on the boundary between the two ends make a row of quads possible.
            size_t extra = k >= 2 ? k - 2 : 1;
            const Vector3 from = m_remeshedVertices[a], to = m_remeshedVertices[b];
            double walked = (m_remeshedVertices[dent.front()] - from).length() + (to - m_remeshedVertices[dent.back()]).length();
            for (size_t j = 0; j + 1 < k; ++j)
                walked += (m_remeshedVertices[dent[j + 1]] - m_remeshedVertices[dent[j]]).length();
            const double local = walked / (double)(k + 1);
            double piece = (to - from).length() / (double)(extra + 1);
            // This core only: a dent that is wider than its row of vertices (the row behind the rim has fewer
            // vertices than the rim lost) would get a row of quads with rim edges of several quad lengths, which
            // the organic core's rule refuses. It is closed with one face of up to seven sides instead, with as
            // many new rim vertices as the width asks for; the passes for six and seven sided faces that follow
            // make quads of it.
            bool onePolygon = false;
            if (piece > 2.5 * local && local > 0.0) {
                const size_t pieces = (size_t)std::llround((to - from).length() / local);
                if (pieces >= 2 && pieces - 1 > extra && k + 2 + (pieces - 1) <= 7) {
                    extra = pieces - 1;
                    piece = (to - from).length() / (double)(extra + 1);
                    onePolygon = true;
                }
            }
            if (!(piece >= 0.2 * local && piece <= 2.5 * local))
                continue;
            std::vector<size_t> rim;
            std::vector<Vector3> created;
            rim.push_back(a);
            for (size_t j = 1; j <= extra; ++j) {
                Vector3 position = from + (to - from) * ((double)j / (double)(extra + 1));
                Vector3 onBoundary;
                if (m_rimGrid.closestPoint(position, 4.0 * m_workingEdge, &onBoundary))
                    position = onBoundary;
                rim.push_back(m_remeshedVertices.size() + created.size());
                created.push_back(position);
            }
            rim.push_back(b);
            std::vector<std::vector<size_t>> faces;
            if (onePolygon) {
                std::vector<size_t> face(dent.rbegin(), dent.rend());
                face.insert(face.end(), rim.begin(), rim.end());
                faces.push_back(std::move(face));
            } else if (1 == k) {
                faces.push_back({ b, dent[0], a, rim[1] });
            } else {
                for (size_t j = 0; j + 1 < k; ++j)
                    faces.push_back({ dent[j + 1], dent[j], rim[j], rim[j + 1] });
            }
            bool free = true;
            for (const auto& face : faces)
                for (size_t j = 0; j < face.size() && free; ++j)
                    free = m_halfEdges.end() == m_halfEdges.find({ face[j], face[(j + 1) % face.size()] });
            if (!free)
                continue;
            ENGINE_LOG << "Fill dent in the rim, vertices:" << k << std::endl;
            filled = true;
            for (const auto& position : created)
                m_remeshedVertices.push_back(position);
            for (const auto& face : faces) {
                m_remeshedPolygons.push_back(face);
                for (size_t j = 0; j < face.size(); ++j)
                    m_halfEdges.insert({ face[j], face[(j + 1) % face.size()] });
            }
        }
    }
    return filled;
}

// A face with more than four sides can have a vertex on the rim that belongs to no other face, with the rim
// running on through it: no corner of the opening, but a leftover of the extraction. Upstream turns two such
// pentagons into quads by collapsing the edge between them, which pulls the rim inwards or leaves a quad with
// three corners in a row. The vertex is taken out of its face instead, and the pentagon is the quad it should
// have been. What counts is how far the rim moves: the vertex goes when it lies within 0.3 working edges of the
// line between its neighbours on the rim, all three taken on the boundary of the working mesh, where the rim's
// vertices end up (snapRim). A real corner of an opening is farther away than that and stays, and so does a
// vertex on a held curve (the end of a crease or of a Loop stroke at the rim).
void QuadExtractor::dissolveRimVertices()
{
    if ((!m_hasCutPlane && !m_keepOpenings) || m_rimGrid.empty() || !(m_workingEdge > 0.0))
        return;
    rebuildHalfEdges();
    std::vector<std::vector<size_t>> loops;
    searchBoundaries(m_halfEdges, &loops);
    std::unordered_map<size_t, size_t> faceCount, faceOf;
    for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex)
        for (const size_t vertex : m_remeshedPolygons[faceIndex]) {
            ++faceCount[vertex];
            faceOf[vertex] = faceIndex;
        }
    const double reach = 0.3 * m_workingEdge;
    const auto onRim = [&](size_t vertex) {
        Vector3 foot;
        return m_rimGrid.closestPoint(m_remeshedVertices[vertex], m_workingEdge, &foot)
            ? foot
            : m_remeshedVertices[vertex];
    };
    bool changed = false;
    for (const auto& loop : loops) {
        const size_t n = loop.size();
        if (n < 6 || !staysOpen(loop))
            continue;
        std::vector<char> gone(n, 0);
        for (size_t i = 0; i < n; ++i) {
            const size_t vertex = loop[i];
            if (1 != faceCount[vertex] || heldVertex(vertex))
                continue;
            auto& face = m_remeshedPolygons[faceOf[vertex]];
            if (face.size() <= 4)
                continue;
            // Its neighbours on the rim as it is now, without the vertices that have just been taken out.
            size_t previous = (i + n - 1) % n, next = (i + 1) % n;
            while (gone[previous] && previous != i)
                previous = (previous + n - 1) % n;
            while (gone[next] && next != i)
                next = (next + 1) % n;
            if (previous == i || next == i || previous == next)
                continue;
            const Vector3 before = onRim(loop[previous]), after = onRim(loop[next]);
            const Vector3 chord = after - before;
            const double chordSquared = chord.lengthSquared();
            if (!(chordSquared > 0.0))
                continue;
            const Vector3 offset = onRim(vertex) - before;
            const double along = Vector3::dotProduct(offset, chord) / chordSquared;
            if (!(along > 0.0 && along < 1.0) || (offset - chord * along).length() > reach)
                continue;
            ENGINE_LOG << "Dissolve rim vertex:" << vertex << std::endl;
            face.erase(std::remove(face.begin(), face.end(), vertex), face.end());
            gone[i] = 1;
            changed = true;
        }
    }
    if (changed)
        rebuildHalfEdges();
}

// The vertices of a rim that stays open belong on the boundary of the working mesh. The clean-up passes can
// pull one of them inwards by merging it with a vertex of the next row; it is put back, unless that would make
// it meet a neighbour on the rim.
void QuadExtractor::snapRim()
{
    if ((!m_hasCutPlane && !m_keepOpenings) || m_rimGrid.empty() || !(m_workingEdge > 0.0))
        return;
    rebuildHalfEdges();
    std::vector<std::vector<size_t>> loops;
    searchBoundaries(m_halfEdges, &loops);
    const double reach = 0.5 * m_workingEdge, exact = 1e-9 * m_workingEdge;
    for (const auto& loop : loops) {
        const size_t n = loop.size();
        if (n < 3 || !staysOpen(loop))
            continue;
        for (size_t i = 0; i < n; ++i) {
            Vector3& position = m_remeshedVertices[loop[i]];
            Vector3 foot;
            double distance = 0.0;
            if (!m_rimGrid.closestPoint(position, reach, &foot, &distance) || !(distance > exact))
                continue;
            const Vector3& before = m_remeshedVertices[loop[(i + n - 1) % n]];
            const Vector3& after = m_remeshedVertices[loop[(i + 1) % n]];
            if ((foot - before).length() < 0.25 * (position - before).length()
                || (foot - after).length() < 0.25 * (position - after).length())
                continue;
            position = foot;
        }
    }
}

void QuadExtractor::fixHoles()
{
    std::vector<std::vector<size_t>> loops;
    searchBoundaries(m_halfEdges, &loops);
    for (auto& loop : loops) {
        // The cut of a symmetric half is never filled, and a real opening only when asked to.
        if (loopOnCutPlane(loop))
            continue;
        if (m_keepOpenings && loopIsRealOpening(loop))
            continue;
        if (loop.size() > 65) {
            ENGINE_LOG << "Ignore long hole at length:" << loop.size() << std::endl;
            continue;
        }
        ENGINE_LOG << "Fixing hole at length:" << loop.size() << "..." << std::endl;
        fixHoleWithQuads(loop, true);
        if (loop.size() >= 4)
            fixHoleWithQuads(loop, false);
    }
}

// RetoPro (round three): fixHoleWithQuads() takes a quad only when no other vertex of the hole falls into it, seen
// along the quad's own normal. That test means something for a flat hole. A hole that goes round a sharp edge or
// a corner (the rim of a plate thinner than a quad) has vertices on two or three sides of the part, every quad of
// it has another vertex "inside", and the hole stayed open, or half open, by the last bit of a coordinate: the
// closed thin plate of the tests came out with 16, 5 and 6 boundary edges at 2000, 4500 and 7000 quads when the
// processor does not fuse multiply-adds, and closed when it does. A hole that is left after both attempts is
// therefore closed without that test (the quads still must not use an edge that has two faces): on a surface
// without an opening there, a quad of poor shape is the smaller fault, and the smoothing and the clean-up passes
// that follow work on it as on any other face.
void QuadExtractor::closeLeftHoles()
{
    rebuildHalfEdges();
    std::vector<std::vector<size_t>> loops;
    searchBoundaries(m_halfEdges, &loops);
    for (auto& loop : loops) {
        if (loopOnCutPlane(loop) || (m_keepOpenings && loopIsRealOpening(loop)) || loop.size() > 65)
            continue;
        ENGINE_LOG << "Closing the hole that was left at length:" << loop.size() << "..." << std::endl;
        fixHoleWithQuads(loop, false, false);
    }
}

void QuadExtractor::fixHoleWithQuads(std::vector<size_t>& hole, bool checkScore, bool checkPlane)
{
    auto recordHalfEdgesOfLastPolygon = [&]() {
        const auto& it = m_remeshedPolygons[m_remeshedPolygons.size() - 1];
        m_capFaces.insert(it);
        for (size_t i = 0; i < it.size(); ++i) {
            size_t j = (i + 1) % it.size();
            m_halfEdges.insert({ it[i], it[j] });
        }
    };

    for (;;) {
        if (hole.size() <= 2) {
            ENGINE_LOG << "fixHoleWithQuads cancel on edge length:" << hole.size() << std::endl;
            return;
        }

        // RetoPro: a hole that is closed is emptied. Upstream left the last four points in it, and the second
        // attempt of fixHoles then put the same quad there once more (four edges with three faces each).
        if (3 == hole.size()) {
            m_remeshedPolygons.push_back({ (size_t)hole[2], (size_t)hole[1], (size_t)hole[0] });
            recordHalfEdgesOfLastPolygon();
            hole.clear();
            return;
        }

        if (4 == hole.size()) {
            m_remeshedPolygons.push_back({ (size_t)hole[3], (size_t)hole[2], (size_t)hole[1], (size_t)hole[0] });
            recordHalfEdgesOfLastPolygon();
            hole.clear();
            return;
        }

        std::vector<std::pair<int, double>> edgeScores;
        edgeScores.reserve(hole.size());
        for (int i = 0; i < hole.size(); ++i) {
            int h = (i + hole.size() - 1) % hole.size();
            int j = (i + 1) % hole.size();
            int k = (j + 1) % hole.size();
            auto left = (m_remeshedVertices[hole[h]] - m_remeshedVertices[hole[i]]).normalized();
            auto right = (m_remeshedVertices[hole[k]] - m_remeshedVertices[hole[j]]).normalized();
            edgeScores.push_back({ i, Vector3::dotProduct(left, right) });
        }
        std::sort(edgeScores.begin(), edgeScores.end(), [](const std::pair<int, double>& first, const std::pair<int, double>& second) {
            return first.second < second.second;
        });
        bool holeChanged = false;
        for (int edgeIndex = edgeScores.size() - 1; edgeIndex >= 0; --edgeIndex) {
            const auto& score = edgeScores[edgeIndex];
            if (checkScore) {
                if (score.second <= 0) {
                    ENGINE_LOG << "fixHoleWithQuads failed, highest score(dot):" << score.second << std::endl;
                    return;
                }
            }
            int i = score.first;
            int h = (i + hole.size() - 1) % hole.size();
            int j = (i + 1) % hole.size();
            int k = (j + 1) % hole.size();
            std::vector<size_t> candidate = { (size_t)hole[k], (size_t)hole[j], (size_t)hole[i], (size_t)hole[h] };
            if (m_halfEdges.end() != m_halfEdges.find({ candidate[0], candidate[1] }) || m_halfEdges.end() != m_halfEdges.find({ candidate[1], candidate[2] }) || m_halfEdges.end() != m_halfEdges.find({ candidate[2], candidate[3] }) || m_halfEdges.end() != m_halfEdges.find({ candidate[3], candidate[0] })) {
                ENGINE_LOG << "fixHoleWithQuads ignore score:" << score.second << " because conflicts with existed quads" << std::endl;
                continue;
            }
            std::vector<size_t> remainPoints;
            for (int w = 0; w < hole.size(); ++w) {
                if (w == i || w == j || w == h || w == k)
                    continue;
                remainPoints.push_back(hole[w]);
            }
            if (checkPlane && (testPointInTriangle(m_remeshedVertices, { candidate[0], candidate[1], candidate[2] }, remainPoints) || testPointInTriangle(m_remeshedVertices, { candidate[2], candidate[3], candidate[0] }, remainPoints))) {
                ENGINE_LOG << "fixHoleWithQuads ignore score:" << score.second << " because other point in the same loop fall into quad plane" << std::endl;
                continue;
            }
            m_remeshedPolygons.push_back(candidate);
            recordHalfEdgesOfLastPolygon();

            std::vector<size_t> newHole;
            for (int w = 0; w < hole.size(); ++w) {
                if (w == i || w == j)
                    continue;
                newHole.push_back(hole[w]);
            }
            hole = newHole;
            holeChanged = true;
            break;
        }
        if (!holeChanged)
            break;
    }
}

void QuadExtractor::searchBoundaries(const std::set<std::pair<size_t, size_t>>& halfEdges,
    std::vector<std::vector<size_t>>* loops)
{
    ENGINE_LOG << "Searching boundaries..." << std::endl;

    std::unordered_map<size_t, std::unordered_set<size_t>> nextMap;
    for (const auto& it : halfEdges) {
        if (halfEdges.end() != halfEdges.find({ it.second, it.first }))
            continue;
        nextMap[it.first].insert(it.second);
    }

    while (!nextMap.empty()) {
        auto it = nextMap.begin();
        std::vector<size_t> loop;
        size_t startVertex = it->first;
        bool validate = false;
        ENGINE_LOG << "Searching loop from:" << startVertex << std::endl;
        while (it != nextMap.end()) {
            if (startVertex == it->first && loop.size() >= 3) {
                ENGINE_LOG << "Found valid loop, size:" << loop.size() << std::endl;
                validate = true;
                break;
            }
            // RetoPro: a walk that runs into a ring which does not hold its start would go round that ring
            // for ever. No loop has more vertices than there are in the map.
            if (loop.size() > nextMap.size())
                break;
            ENGINE_LOG << "Loop add vertex:" << it->first << std::endl;
            loop.push_back(it->first);
            if (it->second.size() != 1) {
                ENGINE_LOG << "Break loop, because of next size:" << it->second.size() << std::endl;
                break;
            }
            it = nextMap.find(*it->second.begin());
        }
        for (const auto& v : loop)
            nextMap.erase(v);
        if (validate)
            loops->push_back(loop);
    }

    ENGINE_LOG << "Searching boundaries done" << std::endl;
}

bool QuadExtractor::removeIsolatedFaces()
{
    std::vector<std::vector<std::vector<size_t>>> quadsIslands;
    MeshSeparator::splitToIslands(m_remeshedPolygons, quadsIslands);
    if (quadsIslands.empty())
        return false;
    const auto largest = std::max_element(quadsIslands.begin(), quadsIslands.end(), [&](const std::vector<std::vector<size_t>>& first, const std::vector<std::vector<size_t>>& second) {
        return first.size() < second.size();
    });
    // RetoPro (review round two, finding HC2-2): upstream kept the largest group of faces alone. Where a neck
    // thinner than a quad is not extracted, the model falls into two finished halves, and one of them was thrown
    // away (two spheres joined by a thin neck: coverage 0.50). A group that is a whole part stays (wholePart).
    std::vector<std::vector<size_t>> kept = *largest;
    for (auto group = quadsIslands.begin(); group != quadsIslands.end(); ++group) {
        if (group == largest || !wholePart(*group, largest->size()))
            continue;
        ENGINE_LOG << "Keep a group of " << group->size() << " faces beside the largest of " << largest->size() << std::endl;
        kept.insert(kept.end(), group->begin(), group->end());
    }
    m_remeshedPolygons = std::move(kept);
    return true;
}

// A group of faces beside the largest one is a part of the model, not a fragment of a torn surface, when it has at
// least a fiftieth of the faces of the largest and the rim along which it came off is short for its size: at most
// twice the root of its face count in edges. A patch torn out of a surface has three and a half to four times the
// root (a disc, a square), half a sphere two and a half; a part that hung on a neck has a few edges. The rim is
// counted as it was before fixHoles() closed it; edges on the boundary of the working mesh (an opening of the
// input, the cut of a symmetric half) are no tear and do not count.
bool QuadExtractor::wholePart(const std::vector<std::vector<size_t>>& group, size_t largest) const
{
    if (group.size() < 4 || 50 * group.size() < largest)
        return false;
    std::vector<uint64_t> edges;
    for (const auto& face : group) {
        if (m_capFaces.end() != m_capFaces.find(face))
            continue;
        for (size_t i = 0; i < face.size(); ++i) {
            const size_t a = face[i], b = face[(i + 1) % face.size()];
            if (a > 0xffffffffu || b > 0xffffffffu)
                return false;
            edges.push_back(EdgeSet::key(a, b));
        }
    }
    if (edges.empty())
        return false;
    std::sort(edges.begin(), edges.end());
    const auto onBoundary = [&](size_t vertex) {
        return !m_rimGrid.empty() && m_rimGrid.near(m_remeshedVertices[vertex], m_workingEdge);
    };
    size_t rim = 0;
    for (size_t i = 0; i < edges.size();) {
        size_t j = i + 1;
        while (j < edges.size() && edges[j] == edges[i])
            ++j;
        if (1 == j - i && !(onBoundary((size_t)(edges[i] >> 32)) && onBoundary((size_t)(edges[i] & 0xffffffffu))))
            ++rim;
        i = j;
    }
    return rim * rim <= 4 * group.size();
}

bool QuadExtractor::removeNonManifoldFaces()
{
    bool changed = false;
    std::map<std::pair<size_t, size_t>, size_t> edgeToFaceMap;
    MeshSeparator::buildEdgeToFaceMap(m_remeshedPolygons, edgeToFaceMap);
    std::unordered_map<size_t, size_t> vertexOpenBoundaryCountMap;
    for (const auto& it : edgeToFaceMap) {
        if (edgeToFaceMap.end() != edgeToFaceMap.find({ it.first.second, it.first.first }))
            continue;
        vertexOpenBoundaryCountMap[it.first.first]++;
        vertexOpenBoundaryCountMap[it.first.second]++;
    }
    std::vector<std::vector<size_t>> manifoldFaces;
    for (const auto& it : m_remeshedPolygons) {
        bool isNonManifold = false;
        for (size_t i = 0; i < it.size(); ++i) {
            auto findCount = vertexOpenBoundaryCountMap.find(it[i]);
            if (findCount == vertexOpenBoundaryCountMap.end())
                continue;
            if (findCount->second > 2) {
                isNonManifold = true;
                break;
            }
        }
        if (isNonManifold) {
            changed = true;
            continue;
        }
        manifoldFaces.push_back(it);
    }
    m_remeshedPolygons = manifoldFaces;
    return changed;
}

namespace {

    Vector3 closestPointOnTriangle(const Vector3& p,
        const Vector3& a, const Vector3& b, const Vector3& c)
    {
        const auto ab = b - a;
        const auto ac = c - a;
        const auto ap = p - a;
        double d1 = Vector3::dotProduct(ab, ap);
        double d2 = Vector3::dotProduct(ac, ap);
        if (d1 <= 0.0 && d2 <= 0.0)
            return a;

        const auto bp = p - b;
        double d3 = Vector3::dotProduct(ab, bp);
        double d4 = Vector3::dotProduct(ac, bp);
        if (d3 >= 0.0 && d4 <= d3)
            return b;

        double vc = d1 * d4 - d3 * d2;
        if (vc <= 0.0 && d1 >= 0.0 && d3 <= 0.0) {
            double denom = d1 - d3;
            double v = 0.0 != denom ? d1 / denom : 0.0;
            return a + v * ab;
        }

        const auto cp = p - c;
        double d5 = Vector3::dotProduct(ab, cp);
        double d6 = Vector3::dotProduct(ac, cp);
        if (d6 >= 0.0 && d5 <= d6)
            return c;

        double vb = d5 * d2 - d1 * d6;
        if (vb <= 0.0 && d2 >= 0.0 && d6 <= 0.0) {
            double denom = d2 - d6;
            double w = 0.0 != denom ? d2 / denom : 0.0;
            return a + w * ac;
        }

        double va = d3 * d6 - d5 * d4;
        if (va <= 0.0 && (d4 - d3) >= 0.0 && (d5 - d6) >= 0.0) {
            double denom = (d4 - d3) + (d5 - d6);
            double w = 0.0 != denom ? (d4 - d3) / denom : 0.0;
            return b + w * (c - b);
        }

        double denom = va + vb + vc;
        if (0.0 == denom)
            return a;
        double v = vb / denom;
        double w = vc / denom;
        return a + ab * v + ac * w;
    }

}

void QuadExtractor::smoothAndProject(size_t iterations,
    const std::unordered_set<size_t>* movableVertices)
{
    if (0 == iterations
        || m_remeshedVertices.empty()
        || m_remeshedPolygons.empty()
        || nullptr == m_vertices
        || nullptr == m_triangles
        || m_triangles->empty())
        return;

    std::vector<std::unordered_set<size_t>> neighbors(m_remeshedVertices.size());
    std::map<std::pair<size_t, size_t>, size_t> edgeUseCount;
    for (const auto& face : m_remeshedPolygons) {
        for (size_t i = 0; i < face.size(); ++i) {
            size_t j = (i + 1) % face.size();
            if (face[i] >= neighbors.size() || face[j] >= neighbors.size())
                continue;
            neighbors[face[i]].insert(face[j]);
            neighbors[face[j]].insert(face[i]);
            ++edgeUseCount[std::make_pair(std::min(face[i], face[j]),
                std::max(face[i], face[j]))];
        }
    }
    std::vector<bool> locked(m_remeshedVertices.size(), false);
    if (nullptr != movableVertices) {
        for (size_t i = 0; i < locked.size(); ++i)
            locked[i] = movableVertices->end() == movableVertices->find(i);
    }
    for (const auto& it : edgeUseCount) {
        if (1 == it.second) {
            locked[it.first.first] = true;
            locked[it.first.second] = true;
        }
    }

    std::vector<::Vector3> targetVertices;
    targetVertices.reserve(m_vertices->size());
    for (const auto& it : *m_vertices)
        targetVertices.push_back(::Vector3(it.x(), it.y(), it.z()));

    std::vector<AxisAlignedBoudingBox> triangleBoxes(m_triangles->size());
    std::vector<size_t> triangleIndices(m_triangles->size());
    AxisAlignedBoudingBox groupBox;
    for (size_t i = 0; i < m_triangles->size(); ++i) {
        const auto& triangle = (*m_triangles)[i];
        for (size_t k = 0; k < 3; ++k) {
            triangleBoxes[i].update(targetVertices[triangle[k]]);
            groupBox.update(targetVertices[triangle[k]]);
        }
        triangleBoxes[i].updateCenter();
        triangleIndices[i] = i;
    }
    groupBox.updateCenter();
    AxisAlignedBoudingBoxTree tree(&triangleBoxes, triangleIndices, groupBox);

    // Average quad edge length drives the initial search radius
    double totalEdgeLength = 0.0;
    size_t edgeNum = 0;
    for (const auto& it : edgeUseCount) {
        totalEdgeLength += (m_remeshedVertices[it.first.first] - m_remeshedVertices[it.first.second]).length();
        ++edgeNum;
    }
    if (0 == edgeNum)
        return;
    const double averageEdgeLength = totalEdgeLength / edgeNum;
    if (averageEdgeLength <= 0.0)
        return;

    auto projectToTargetMesh = [&](const Vector3& position, Vector3* projected) {
        for (double radius = averageEdgeLength; radius <= averageEdgeLength * 8.0; radius *= 2.0) {
            std::vector<AxisAlignedBoudingBox> queryBoxes(1);
            queryBoxes[0].update(::Vector3(position.x() - radius, position.y() - radius, position.z() - radius));
            queryBoxes[0].update(::Vector3(position.x() + radius, position.y() + radius, position.z() + radius));
            queryBoxes[0].updateCenter();
            AxisAlignedBoudingBoxTree queryTree(&queryBoxes, { 0 }, queryBoxes[0]);
            std::vector<std::pair<size_t, size_t>> pairs;
            tree.test(tree.root(), queryTree.root(), &queryBoxes, &pairs);
            double minDistance2 = std::numeric_limits<double>::max();
            for (const auto& it : pairs) {
                const auto& triangle = (*m_triangles)[it.first];
                const auto candidate = closestPointOnTriangle(position,
                    (*m_vertices)[triangle[0]],
                    (*m_vertices)[triangle[1]],
                    (*m_vertices)[triangle[2]]);
                double distance2 = (candidate - position).lengthSquared();
                if (distance2 < minDistance2) {
                    minDistance2 = distance2;
                    *projected = candidate;
                }
            }
            if (minDistance2 < std::numeric_limits<double>::max())
                return true;
        }
        return false;
    };

    // A vertex on a held curve slides along it, between its two neighbours on the same curve. One with another
    // number of such neighbours, or where two curves cross, stays.
    std::vector<int> heldCurve;
    if (!m_heldGrid.empty()) {
        heldCurve.assign(m_remeshedVertices.size(), -1);
        tbb::parallel_for(tbb::blocked_range<size_t>(0, heldCurve.size()),
            [&](const tbb::blocked_range<size_t>& range) {
                for (size_t i = range.begin(); i != range.end(); ++i)
                    if (!locked[i] && !neighbors[i].empty())
                        heldCurve[i] = heldCurveAt(m_remeshedVertices[i]);
            });
        for (size_t i = 0; i < heldCurve.size(); ++i) {
            if (-1 == heldCurve[i])
                continue;
            if (-2 == heldCurve[i]) {
                locked[i] = true;
                continue;
            }
            // Its neighbours on the same curve, in ascending order so that the sum does not depend on the set.
            const GuideCurve& curve = m_heldGrid.curve((size_t)heldCurve[i]);
            size_t onCurve = 0;
            for (const auto& neighbor : neighbors[i])
                if (curve.closest(m_remeshedVertices[neighbor], nullptr) <= m_heldTolerance)
                    ++onCurve;
            if (2 != onCurve)
                locked[i] = true;
        }
    }

    // Both passes below already read one buffer and write another, and the
    // projection only reads the bounding box tree, so each vertex is independent
    // and the parallel result is the same as the serial one.
    const double smoothFactor = 0.5;
    for (size_t iteration = 0; iteration < iterations; ++iteration) {
        std::vector<Vector3> smoothedVertices(m_remeshedVertices);
        tbb::parallel_for(tbb::blocked_range<size_t>(0, m_remeshedVertices.size()),
            [&](const tbb::blocked_range<size_t>& range) {
                for (size_t i = range.begin(); i != range.end(); ++i) {
                    if (locked[i] || neighbors[i].empty())
                        continue;
                    if (!heldCurve.empty() && heldCurve[i] >= 0) {
                        const GuideCurve& curve = m_heldGrid.curve((size_t)heldCurve[i]);
                        size_t first = std::numeric_limits<size_t>::max(), second = std::numeric_limits<size_t>::max();
                        for (const auto& neighbor : neighbors[i]) {
                            if (curve.closest(m_remeshedVertices[neighbor], nullptr) > m_heldTolerance)
                                continue;
                            if (neighbor < first) {
                                second = first;
                                first = neighbor;
                            } else if (neighbor < second) {
                                second = neighbor;
                            }
                        }
                        if (second >= m_remeshedVertices.size())
                            continue;
                        const Vector3 center = (m_remeshedVertices[first] + m_remeshedVertices[second]) * 0.5;
                        smoothedVertices[i] = m_remeshedVertices[i] + smoothFactor * (center - m_remeshedVertices[i]);
                        continue;
                    }
                    Vector3 center;
                    for (const auto& neighbor : neighbors[i])
                        center += m_remeshedVertices[neighbor];
                    center /= (double)neighbors[i].size();
                    smoothedVertices[i] = m_remeshedVertices[i] + smoothFactor * (center - m_remeshedVertices[i]);
                }
            });
        tbb::parallel_for(tbb::blocked_range<size_t>(0, smoothedVertices.size()),
            [&](const tbb::blocked_range<size_t>& range) {
                for (size_t i = range.begin(); i != range.end(); ++i) {
                    if (locked[i] || neighbors[i].empty())
                        continue;
                    if (!heldCurve.empty() && heldCurve[i] >= 0) {
                        Vector3 onCurve = smoothedVertices[i];
                        m_heldGrid.curve((size_t)heldCurve[i]).closest(smoothedVertices[i], nullptr, &onCurve);
                        smoothedVertices[i] = onCurve;
                        continue;
                    }
                    Vector3 projected;
                    if (projectToTargetMesh(smoothedVertices[i], &projected))
                        smoothedVertices[i] = projected;
                }
            });
        m_remeshedVertices = std::move(smoothedVertices);
    }
}

void QuadExtractor::splitSixEdgeFaces()
{
    if (m_remeshedVertices.empty() || m_remeshedPolygons.empty())
        return;

    std::unordered_map<size_t, std::unordered_set<size_t>> vertexNeighbors;
    for (const auto& face : m_remeshedPolygons) {
        for (size_t i = 0; i < face.size(); ++i) {
            size_t j = (i + 1) % face.size();
            vertexNeighbors[face[i]].insert(face[j]);
            vertexNeighbors[face[j]].insert(face[i]);
        }
    }

    auto flowScoreAt = [&](size_t vertex, const Vector3& direction,
                           const std::unordered_set<size_t>& faceNeighbors) {
        double best = -1.0;
        const auto& findNeighbors = vertexNeighbors.find(vertex);
        if (vertexNeighbors.end() == findNeighbors)
            return 0.0;
        bool found = false;
        for (const auto& neighbor : findNeighbors->second) {
            if (faceNeighbors.end() != faceNeighbors.find(neighbor))
                continue;
            auto incoming = (m_remeshedVertices[vertex] - m_remeshedVertices[neighbor]).normalized();
            double score = Vector3::dotProduct(incoming, direction);
            if (score > best)
                best = score;
            found = true;
        }
        return found ? best : 0.0;
    };

    auto cornerScore = [&](const std::vector<size_t>& quad) {
        double total = 0.0;
        for (size_t i = 0; i < quad.size(); ++i) {
            size_t h = (i + quad.size() - 1) % quad.size();
            size_t j = (i + 1) % quad.size();
            auto left = (m_remeshedVertices[quad[h]] - m_remeshedVertices[quad[i]]).normalized();
            auto right = (m_remeshedVertices[quad[j]] - m_remeshedVertices[quad[i]]).normalized();
            total += std::abs(Vector3::dotProduct(left, right));
        }
        return -total / quad.size();
    };

    size_t splitNum = 0;
    std::vector<std::vector<size_t>> polygons;
    polygons.reserve(m_remeshedPolygons.size());
    for (const auto& face : m_remeshedPolygons) {
        if (6 != face.size()) {
            polygons.push_back(face);
            continue;
        }
        std::unordered_set<size_t> uniqueVertices(face.begin(), face.end());
        if (6 != uniqueVertices.size()) {
            polygons.push_back(face);
            continue;
        }

        int bestCorner = -1;
        double bestScore = 0.0;
        for (size_t i = 0; i < 3; ++i) {
            size_t a = face[i];
            size_t b = face[i + 3];
            const auto& findNeighbors = vertexNeighbors.find(a);
            if (vertexNeighbors.end() != findNeighbors
                && findNeighbors->second.end() != findNeighbors->second.find(b)) {
                continue;
            }
            auto direction = (m_remeshedVertices[b] - m_remeshedVertices[a]).normalized();
            std::unordered_set<size_t> aFaceNeighbors = {
                face[(i + 5) % 6], face[(i + 1) % 6], b
            };
            std::unordered_set<size_t> bFaceNeighbors = {
                face[(i + 2) % 6], face[(i + 4) % 6], a
            };
            double score = flowScoreAt(a, direction, aFaceNeighbors)
                + flowScoreAt(b, -direction, bFaceNeighbors);
            score += cornerScore({ face[i], face[(i + 1) % 6], face[(i + 2) % 6], face[i + 3] });
            score += cornerScore({ face[i + 3], face[(i + 4) % 6], face[(i + 5) % 6], face[i] });
            if (-1 == bestCorner || score > bestScore) {
                bestCorner = (int)i;
                bestScore = score;
            }
        }
        if (-1 == bestCorner) {
            ENGINE_LOG << "Six edge face kept, no diagonal available" << std::endl;
            polygons.push_back(face);
            continue;
        }

        size_t i = (size_t)bestCorner;
        polygons.push_back({ face[i], face[(i + 1) % 6], face[(i + 2) % 6], face[i + 3] });
        polygons.push_back({ face[i + 3], face[(i + 4) % 6], face[(i + 5) % 6], face[i] });
        ++splitNum;
        vertexNeighbors[face[i]].insert(face[i + 3]);
        vertexNeighbors[face[i + 3]].insert(face[i]);
    }

    if (0 == splitNum)
        return;

    ENGINE_LOG << "Split six edge faces:" << splitNum << std::endl;
    m_remeshedPolygons = std::move(polygons);
    rebuildHalfEdges();
}

void QuadExtractor::convertTriangleAndFiveEdgeFans()
{
    if (m_remeshedVertices.empty() || m_remeshedPolygons.empty())
        return;

    using Edge = std::pair<size_t, size_t>;
    const auto edgeOf = [](size_t a, size_t b) {
        return std::make_pair(std::min(a, b), std::max(a, b));
    };
    const auto hasRepeatedVertex = [](const std::vector<size_t>& face) {
        std::unordered_set<size_t> vertices(face.begin(), face.end());
        return vertices.size() != face.size();
    };
    const size_t noVertex = std::numeric_limits<size_t>::max();
    Vector3 addedPosition;
    size_t addedVertex = noVertex;
    const auto positionOf = [&](size_t vertex) {
        return vertex == addedVertex ? addedPosition : m_remeshedVertices[vertex];
    };
    const auto faceNormal = [&](const std::vector<size_t>& face) {
        Vector3 normal;
        const auto origin = positionOf(face[0]);
        for (size_t i = 1; i + 1 < face.size(); ++i) {
            normal += Vector3::crossProduct(positionOf(face[i]) - origin,
                positionOf(face[i + 1]) - origin);
        }
        return normal;
    };
    const size_t maxValence = 6;
    const size_t minFanValence = 4;
    const size_t maxFanValence = 6;

    size_t convertNum = 0;
    std::unordered_set<size_t> convertedVertices;
    for (;;) {
        std::map<Edge, std::vector<size_t>> edgeFaces;
        std::unordered_map<size_t, std::unordered_set<size_t>> vertexNeighbors;
        std::unordered_map<size_t, std::vector<size_t>> vertexFaces;
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            const auto& face = m_remeshedPolygons[faceIndex];
            for (size_t i = 0; i < face.size(); ++i) {
                const size_t j = (i + 1) % face.size();
                edgeFaces[edgeOf(face[i], face[j])].push_back(faceIndex);
                vertexNeighbors[face[i]].insert(face[j]);
                vertexNeighbors[face[j]].insert(face[i]);
            }
            for (const auto& vertex : face)
                vertexFaces[vertex].push_back(faceIndex);
        }

        std::unordered_set<size_t> borderVertices;
        for (const auto& it : edgeFaces) {
            if (2 == it.second.size())
                continue;
            borderVertices.insert(it.first.first);
            borderVertices.insert(it.first.second);
        }

        const auto fanAround = [&](size_t vertex, std::vector<size_t>* fan) {
            fan->clear();
            const auto& findFaces = vertexFaces.find(vertex);
            if (vertexFaces.end() == findFaces || findFaces->second.empty())
                return false;
            const size_t startFace = findFaces->second.front();
            size_t currentFace = startFace;
            for (;;) {
                fan->push_back(currentFace);
                if (fan->size() > findFaces->second.size())
                    return false;
                const auto& face = m_remeshedPolygons[currentFace];
                size_t at = face.size();
                for (size_t i = 0; i < face.size(); ++i) {
                    if (vertex == face[i]) {
                        at = i;
                        break;
                    }
                }
                if (at >= face.size())
                    return false;
                const auto& incident = edgeFaces[edgeOf(vertex, face[(at + 1) % face.size()])];
                if (2 != incident.size())
                    return false;
                currentFace = incident[0] == currentFace ? incident[1] : incident[0];
                if (currentFace == startFace)
                    break;
            }
            return fan->size() == findFaces->second.size();
        };

        std::unordered_set<size_t> touchedVertices;
        size_t roundConvertNum = 0;
        std::set<size_t> fanVertices;
        for (const auto& it : vertexNeighbors) {
            if (it.second.size() >= minFanValence && it.second.size() <= maxFanValence)
                fanVertices.insert(it.first);
        }
        for (const auto& vertex : fanVertices) {
            if (touchedVertices.end() != touchedVertices.find(vertex)
                || borderVertices.end() != borderVertices.find(vertex))
                continue;
            std::vector<size_t> fan;
            if (!fanAround(vertex, &fan) || fan.size() != vertexNeighbors[vertex].size())
                continue;

            size_t trianglePosition = fan.size();
            size_t pentagonPosition = fan.size();
            bool wellFormed = true;
            for (size_t i = 0; i < fan.size() && wellFormed; ++i) {
                const auto& face = m_remeshedPolygons[fan[i]];
                if (hasRepeatedVertex(face)) {
                    wellFormed = false;
                } else if (3 == face.size()) {
                    if (trianglePosition < fan.size())
                        wellFormed = false;
                    trianglePosition = i;
                } else if (5 == face.size()) {
                    if (pentagonPosition < fan.size())
                        wellFormed = false;
                    pentagonPosition = i;
                } else if (4 != face.size()) {
                    wellFormed = false;
                }
            }
            if (!wellFormed || trianglePosition >= fan.size() || pentagonPosition >= fan.size())
                continue;

            const size_t forwardGap = (pentagonPosition + fan.size() - trianglePosition) % fan.size();
            const size_t backwardGap = fan.size() - forwardGap;
            if (2 != std::min(forwardGap, backwardGap))
                continue;
            const size_t runStart = forwardGap <= backwardGap ? trianglePosition : pentagonPosition;
            std::vector<size_t> run;
            run.reserve(3);
            for (size_t i = 0; i < 3; ++i)
                run.push_back(fan[(runStart + i) % fan.size()]);

            std::set<std::pair<size_t, size_t>> directedEdges;
            for (const auto& faceIndex : run) {
                const auto& face = m_remeshedPolygons[faceIndex];
                for (size_t i = 0; i < face.size(); ++i)
                    directedEdges.insert({ face[i], face[(i + 1) % face.size()] });
            }
            std::unordered_map<size_t, size_t> boundaryNext;
            std::vector<Edge> buriedEdges;
            bool simpleBoundary = true;
            for (const auto& it : directedEdges) {
                if (directedEdges.end() != directedEdges.find({ it.second, it.first })) {
                    if (it.first < it.second)
                        buriedEdges.push_back(edgeOf(it.first, it.second));
                    continue;
                }
                if (!boundaryNext.insert({ it.first, it.second }).second) {
                    simpleBoundary = false;
                    break;
                }
            }
            if (!simpleBoundary || 8 != boundaryNext.size() || 2 != buriedEdges.size())
                continue;
            bool buriedAtFanVertex = true;
            for (const auto& edge : buriedEdges) {
                if (vertex != edge.first && vertex != edge.second) {
                    buriedAtFanVertex = false;
                    break;
                }
            }
            if (!buriedAtFanVertex)
                continue;

            std::vector<size_t> octagon;
            octagon.reserve(8);
            size_t walk = vertex;
            for (size_t i = 0; i < 8; ++i) {
                octagon.push_back(walk);
                const auto& findNext = boundaryNext.find(walk);
                if (boundaryNext.end() == findNext)
                    break;
                walk = findNext->second;
            }
            if (8 != octagon.size() || walk != vertex || hasRepeatedVertex(octagon))
                continue;
            bool touched = false;
            for (const auto& corner : octagon) {
                if (touchedVertices.end() != touchedVertices.find(corner)) {
                    touched = true;
                    break;
                }
            }
            if (touched)
                continue;

            bool lopsided = false;
            for (size_t i = 0; i < 8 && !lopsided; i += 2) {
                size_t valence = vertexNeighbors[octagon[i]].size();
                for (const auto& edge : buriedEdges) {
                    if (octagon[i] == edge.first || octagon[i] == edge.second)
                        --valence;
                }
                if (++valence > maxValence)
                    lopsided = true;
            }
            if (lopsided)
                continue;

            addedVertex = m_remeshedVertices.size();
            addedPosition = Vector3();
            for (size_t i = 0; i < 8; i += 2)
                addedPosition += m_remeshedVertices[octagon[i]];
            addedPosition /= 4.0;

            std::vector<std::vector<size_t>> quads;
            quads.reserve(4);
            for (size_t i = 0; i < 8; i += 2) {
                quads.push_back({ octagon[i], octagon[(i + 1) % 8],
                    octagon[(i + 2) % 8], addedVertex });
            }

            Vector3 oldNormal;
            for (const auto& faceIndex : run)
                oldNormal += faceNormal(m_remeshedPolygons[faceIndex]);
            bool shaped = true;
            for (const auto& quad : quads) {
                if (Vector3::dotProduct(oldNormal, faceNormal(quad)) <= 0.0) {
                    shaped = false;
                    break;
                }
            }
            if (!shaped) {
                addedVertex = noVertex;
                continue;
            }

            m_remeshedVertices.push_back(addedPosition);
            for (size_t i = 0; i < quads.size(); ++i) {
                if (i < run.size())
                    m_remeshedPolygons[run[i]] = quads[i];
                else
                    m_remeshedPolygons.push_back(quads[i]);
            }
            touchedVertices.insert(octagon.begin(), octagon.end());
            convertedVertices.insert(octagon.begin(), octagon.end());
            convertedVertices.insert(addedVertex);
            addedVertex = noVertex;
            ++roundConvertNum;
        }

        if (0 == roundConvertNum)
            break;
        convertNum += roundConvertNum;
    }

    if (0 == convertNum)
        return;

    ENGINE_LOG << "Convert triangle and five edge fans:" << convertNum << std::endl;
    rebuildHalfEdges();

    smoothAroundVertices(convertedVertices, 3, 5);
}

void QuadExtractor::collapseThreeValenceDiagonals()
{
    if (m_remeshedVertices.empty() || m_remeshedPolygons.empty())
        return;

    using Edge = std::pair<size_t, size_t>;
    const auto edgeOf = [](size_t a, size_t b) {
        return std::make_pair(std::min(a, b), std::max(a, b));
    };
    const auto hasRepeatedVertex = [](const std::vector<size_t>& face) {
        std::unordered_set<size_t> vertices(face.begin(), face.end());
        return vertices.size() != face.size();
    };
    const auto canonicalFace = [](const std::vector<size_t>& face) {
        std::vector<size_t> best;
        std::vector<size_t> reversed(face.rbegin(), face.rend());
        for (const std::vector<size_t>* winding : {
                 &face, static_cast<const std::vector<size_t>*>(&reversed) }) {
            for (size_t start = 0; start < winding->size(); ++start) {
                std::vector<size_t> candidate;
                candidate.reserve(winding->size());
                for (size_t i = 0; i < winding->size(); ++i)
                    candidate.push_back((*winding)[(start + i) % winding->size()]);
                if (best.empty() || candidate < best)
                    best = std::move(candidate);
            }
        }
        return best;
    };
    const size_t noVertex = std::numeric_limits<size_t>::max();
    const size_t noFace = std::numeric_limits<size_t>::max();
    Vector3 addedPosition;
    size_t addedVertex = noVertex;
    const auto positionOf = [&](size_t vertex) {
        return vertex == addedVertex ? addedPosition : m_remeshedVertices[vertex];
    };
    const auto faceNormal = [&](const std::vector<size_t>& face) {
        Vector3 normal;
        const auto origin = positionOf(face[0]);
        for (size_t i = 1; i + 1 < face.size(); ++i) {
            normal += Vector3::crossProduct(positionOf(face[i]) - origin,
                positionOf(face[i + 1]) - origin);
        }
        return normal;
    };
    // The quad closes up along the diagonal, so the two corners left standing each
    // hand one neighbor over to the point in the middle. Three neighbors is as low
    // as a corner may go before it turns into a doublet, so the sides need four
    const size_t minSideValence = 4;

    // Two three valence points facing each other across a quad are the two halves of
    // a single point which the extraction split apart, the quad between them is the
    // gap. Collapsing the diagonal puts a point back in the middle carrying the four
    // neighbors the pair had between them, and takes the quad away along with both
    // singularities, the sides paying for it with one neighbor each
    std::set<Edge> rejectedDiagonals;
    std::unordered_set<size_t> collapsedVertices;
    size_t collapseCount = 0;
    // RetoPro: the maps are made again only after a collapse. A candidate that is refused leaves the mesh as it
    // is, and upstream made all of them again for it.
    std::map<Edge, std::vector<size_t>> edgeFaces;
    std::unordered_map<size_t, std::unordered_set<size_t>> vertexNeighbors;
    std::unordered_map<size_t, size_t> vertexFaceCounts;
    std::unordered_set<size_t> borderVertices;
    bool meshChanged = true;
    for (;;) {
        if (meshChanged) {
            edgeFaces.clear();
            vertexNeighbors.clear();
            vertexFaceCounts.clear();
            for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
                const auto& face = m_remeshedPolygons[faceIndex];
                for (size_t i = 0; i < face.size(); ++i) {
                    const size_t j = (i + 1) % face.size();
                    edgeFaces[edgeOf(face[i], face[j])].push_back(faceIndex);
                    vertexNeighbors[face[i]].insert(face[j]);
                    vertexNeighbors[face[j]].insert(face[i]);
                }
                for (const auto& vertex : face)
                    ++vertexFaceCounts[vertex];
            }

            // A three valence point on a border is what a border looks like, not a defect
            borderVertices.clear();
            for (const auto& it : edgeFaces) {
                if (2 == it.second.size())
                    continue;
                borderVertices.insert(it.first.first);
                borderVertices.insert(it.first.second);
            }
            meshChanged = false;
        }

        size_t collapsingFace = noFace;
        size_t first = noVertex;
        size_t second = noVertex;
        size_t left = noVertex;
        size_t right = noVertex;
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size()
            && noFace == collapsingFace;
            ++faceIndex) {
            const auto& face = m_remeshedPolygons[faceIndex];
            if (4 != face.size() || hasRepeatedVertex(face))
                continue;
            bool onBorder = false;
            for (const auto& vertex : face) {
                if (borderVertices.end() != borderVertices.find(vertex)) {
                    onBorder = true;
                    break;
                }
            }
            if (onBorder)
                continue;
            for (size_t i = 0; i < 2; ++i) {
                const size_t diagonalFirst = face[i];
                const size_t diagonalSecond = face[i + 2];
                if (rejectedDiagonals.end() != rejectedDiagonals.find(edgeOf(diagonalFirst, diagonalSecond)))
                    continue;
                if (3 != vertexNeighbors[diagonalFirst].size()
                    || 3 != vertexNeighbors[diagonalSecond].size())
                    continue;
                // A closed fan of three faces is the only shape a three valence point
                // may have here, anything else is not the pair this is looking for
                if (3 != vertexFaceCounts[diagonalFirst] || 3 != vertexFaceCounts[diagonalSecond])
                    continue;
                const size_t diagonalLeft = face[(i + 1) % 4];
                const size_t diagonalRight = face[(i + 3) % 4];
                if (vertexNeighbors[diagonalLeft].size() < minSideValence
                    || vertexNeighbors[diagonalRight].size() < minSideValence)
                    continue;
                // The two fans are only allowed to meet at the sides of the quad, any
                // other point shared between them, an edge included, would fold the
                // faces of the merged point over each other
                if (vertexNeighbors[diagonalFirst].end() != vertexNeighbors[diagonalFirst].find(diagonalSecond))
                    continue;
                size_t sharedNum = 0;
                for (const auto& neighbor : vertexNeighbors[diagonalFirst]) {
                    if (vertexNeighbors[diagonalSecond].end() != vertexNeighbors[diagonalSecond].find(neighbor))
                        ++sharedNum;
                }
                if (2 != sharedNum)
                    continue;
                collapsingFace = faceIndex;
                first = diagonalFirst;
                second = diagonalSecond;
                left = diagonalLeft;
                right = diagonalRight;
                break;
            }
        }
        if (noFace == collapsingFace)
            break;

        // The point in the middle stays on an embedded loop that one of the pair is on; two points of loops
        // do not merge across a quad.
        if (!heldMergePosition(first, second, &addedPosition, false)) {
            rejectedDiagonals.insert(edgeOf(first, second));
            continue;
        }
        addedVertex = m_remeshedVertices.size();

        std::vector<std::vector<size_t>> rewritten;
        std::vector<bool> affected;
        rewritten.reserve(m_remeshedPolygons.size());
        affected.reserve(m_remeshedPolygons.size());
        bool valid = true;
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size() && valid; ++faceIndex) {
            if (collapsingFace == faceIndex)
                continue;
            const auto& face = m_remeshedPolygons[faceIndex];
            bool faceAffected = false;
            for (const auto& vertex : face) {
                if (first == vertex || second == vertex) {
                    faceAffected = true;
                    break;
                }
            }
            if (!faceAffected) {
                rewritten.push_back(face);
                affected.push_back(false);
                continue;
            }
            std::vector<size_t> candidate;
            candidate.reserve(face.size());
            for (const auto& vertex : face) {
                const size_t rewrittenVertex = first == vertex || second == vertex
                    ? addedVertex
                    : vertex;
                if (candidate.empty() || candidate.back() != rewrittenVertex)
                    candidate.push_back(rewrittenVertex);
            }
            if (candidate.size() > 1 && candidate.front() == candidate.back())
                candidate.pop_back();
            // The quad is the only face allowed to disappear, the fans around the pair
            // keep every side they came in with
            if (candidate.size() != face.size() || hasRepeatedVertex(candidate)) {
                valid = false;
                break;
            }
            if (Vector3::dotProduct(faceNormal(face), faceNormal(candidate)) <= 0.0) {
                valid = false;
                break;
            }
            rewritten.push_back(std::move(candidate));
            affected.push_back(true);
        }

        if (valid) {
            std::set<std::vector<size_t>> uniqueFaces;
            for (size_t faceIndex = 0; faceIndex < rewritten.size(); ++faceIndex) {
                if (!affected[faceIndex])
                    uniqueFaces.insert(canonicalFace(rewritten[faceIndex]));
            }
            std::map<Edge, size_t> addedEdgeCounts;
            for (size_t faceIndex = 0; faceIndex < rewritten.size() && valid; ++faceIndex) {
                const auto& face = rewritten[faceIndex];
                if (affected[faceIndex]
                    && !uniqueFaces.insert(canonicalFace(face)).second) {
                    valid = false;
                    break;
                }
                for (size_t i = 0; i < face.size(); ++i) {
                    const Edge edge = edgeOf(face[i], face[(i + 1) % face.size()]);
                    if (addedVertex != edge.first && addedVertex != edge.second)
                        continue;
                    if (++addedEdgeCounts[edge] > 2) {
                        valid = false;
                        break;
                    }
                }
            }
        }
        if (!valid) {
            rejectedDiagonals.insert(edgeOf(first, second));
            addedVertex = noVertex;
            continue;
        }

        m_remeshedVertices.push_back(addedPosition);
        m_remeshedPolygons = std::move(rewritten);
        collapsedVertices.insert(addedVertex);
        collapsedVertices.insert(left);
        collapsedVertices.insert(right);
        addedVertex = noVertex;
        ++collapseCount;
        meshChanged = true;
    }

    if (0 == collapseCount)
        return;

    // The two collapsed points are left with no face of their own
    std::map<size_t, size_t> oldToNew;
    std::vector<Vector3> compactedVertices;
    for (const auto& face : m_remeshedPolygons) {
        for (const auto vertex : face) {
            if (oldToNew.end() != oldToNew.find(vertex))
                continue;
            oldToNew[vertex] = compactedVertices.size();
            compactedVertices.push_back(m_remeshedVertices[vertex]);
        }
    }
    for (auto& face : m_remeshedPolygons) {
        for (auto& vertex : face)
            vertex = oldToNew.at(vertex);
    }
    m_remeshedVertices = std::move(compactedVertices);
    std::unordered_set<size_t> compactedCollapsedVertices;
    for (const auto& vertex : collapsedVertices) {
        const auto& findNew = oldToNew.find(vertex);
        if (oldToNew.end() != findNew)
            compactedCollapsedVertices.insert(findNew->second);
    }

    ENGINE_LOG << "Collapse three valence diagonals:" << collapseCount << std::endl;
    rebuildHalfEdges();

    // The point in the middle came from the diagonal, not from the source mesh, pull
    // the patch which closed up around it back onto the surface
    smoothAroundVertices(compactedCollapsedVertices, 3, 5);
}

void QuadExtractor::mergeDoubleSharedEdgeQuads()
{
    if (m_remeshedVertices.empty() || m_remeshedPolygons.empty())
        return;

    const auto hasRepeatedVertex = [](const std::vector<size_t>& face) {
        std::unordered_set<size_t> vertices(face.begin(), face.end());
        return vertices.size() != face.size();
    };
    const auto canonicalFace = [](const std::vector<size_t>& face) {
        std::vector<size_t> best;
        std::vector<size_t> reversed(face.rbegin(), face.rend());
        for (const std::vector<size_t>* winding : {
                 &face, static_cast<const std::vector<size_t>*>(&reversed) }) {
            for (size_t start = 0; start < winding->size(); ++start) {
                std::vector<size_t> candidate;
                candidate.reserve(winding->size());
                for (size_t i = 0; i < winding->size(); ++i)
                    candidate.push_back((*winding)[(start + i) % winding->size()]);
                if (best.empty() || candidate < best)
                    best = std::move(candidate);
            }
        }
        return best;
    };
    const auto indexOfVertex = [](const std::vector<size_t>& face, size_t vertex) {
        for (size_t i = 0; i < face.size(); ++i) {
            if (vertex == face[i])
                return i;
        }
        return face.size();
    };
    const auto faceNormal = [&](const std::vector<size_t>& face) {
        Vector3 normal;
        for (size_t i = 1; i + 1 < face.size(); ++i) {
            normal += Vector3::crossProduct(
                m_remeshedVertices[face[i]] - m_remeshedVertices[face[0]],
                m_remeshedVertices[face[i + 1]] - m_remeshedVertices[face[0]]);
        }
        return normal;
    };

    size_t mergeNum = 0;
    std::unordered_set<size_t> mergedVertices;
    for (;;) {
        std::unordered_map<size_t, std::unordered_set<size_t>> vertexNeighbors;
        std::unordered_map<size_t, std::vector<size_t>> vertexFaces;
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            const auto& face = m_remeshedPolygons[faceIndex];
            for (size_t i = 0; i < face.size(); ++i) {
                const size_t j = (i + 1) % face.size();
                vertexNeighbors[face[i]].insert(face[j]);
                vertexNeighbors[face[j]].insert(face[i]);
            }
            for (const auto& vertex : face)
                vertexFaces[vertex].push_back(faceIndex);
        }

        // Vertices on a boundary edge, which do not move.
        std::set<size_t> borderVertices;
        if (!m_heldGrid.empty()) {
            std::map<std::pair<size_t, size_t>, size_t> edgeUse;
            for (const auto& face : m_remeshedPolygons)
                for (size_t i = 0; i < face.size(); ++i)
                    ++edgeUse[{ std::min(face[i], face[(i + 1) % face.size()]), std::max(face[i], face[(i + 1) % face.size()]) }];
            for (const auto& it : edgeUse)
                if (1 == it.second) {
                    borderVertices.insert(it.first.first);
                    borderVertices.insert(it.first.second);
                }
        }

        std::set<size_t> middleVertices;
        for (const auto& it : vertexNeighbors) {
            if (2 != it.second.size())
                continue;
            const auto& findFaces = vertexFaces.find(it.first);
            if (vertexFaces.end() == findFaces || 2 != findFaces->second.size())
                continue;
            middleVertices.insert(it.first);
        }

        std::set<std::vector<size_t>> existingFaces;
        for (const auto& face : m_remeshedPolygons)
            existingFaces.insert(canonicalFace(face));

        std::unordered_set<size_t> touchedVertices;
        std::unordered_map<size_t, std::vector<size_t>> replacedFaces;
        std::unordered_set<size_t> removedFaces;
        size_t roundMergeNum = 0;
        for (const auto& middle : middleVertices) {
            const auto& faces = vertexFaces[middle];
            const size_t firstFaceIndex = faces[0];
            const size_t secondFaceIndex = faces[1];
            if (firstFaceIndex == secondFaceIndex)
                continue;
            // The two edges of a vertex on an embedded loop are the loop there. It may go only when the nearer
            // of the two far corners takes its place on the loop.
            const bool middleHeld = heldVertex(middle);
            const auto& firstFace = m_remeshedPolygons[firstFaceIndex];
            const auto& secondFace = m_remeshedPolygons[secondFaceIndex];
            if (4 != firstFace.size() || 4 != secondFace.size())
                continue;
            if (hasRepeatedVertex(firstFace) || hasRepeatedVertex(secondFace))
                continue;
            const size_t firstAt = indexOfVertex(firstFace, middle);
            const size_t secondAt = indexOfVertex(secondFace, middle);
            if (firstAt >= firstFace.size() || secondAt >= secondFace.size())
                continue;
            const size_t previous = firstFace[(firstAt + 3) % 4];
            const size_t next = firstFace[(firstAt + 1) % 4];
            if (previous != secondFace[(secondAt + 1) % 4]
                || next != secondFace[(secondAt + 3) % 4])
                continue;
            const size_t firstApex = firstFace[(firstAt + 2) % 4];
            const size_t secondApex = secondFace[(secondAt + 2) % 4];
            if (firstApex == secondApex)
                continue;
            size_t heir = middle;
            if (middleHeld) {
                const double firstDistance = (m_remeshedVertices[firstApex] - m_remeshedVertices[middle]).lengthSquared();
                const double secondDistance = (m_remeshedVertices[secondApex] - m_remeshedVertices[middle]).lengthSquared();
                const bool firstFree = !heldVertex(firstApex) && 0 == borderVertices.count(firstApex);
                const bool secondFree = !heldVertex(secondApex) && 0 == borderVertices.count(secondApex);
                if (firstFree && (!secondFree || firstDistance <= secondDistance))
                    heir = firstApex;
                else if (secondFree)
                    heir = secondApex;
                else
                    continue;
            }
            bool touched = false;
            for (const auto& vertex : { middle, previous, next, firstApex, secondApex }) {
                if (touchedVertices.end() != touchedVertices.find(vertex)) {
                    touched = true;
                    break;
                }
            }
            if (touched)
                continue;

            std::vector<size_t> merged { firstApex, previous, secondApex, next };
            if (hasRepeatedVertex(merged))
                continue;
            if (existingFaces.end() != existingFaces.find(canonicalFace(merged)))
                continue;
            if (Vector3::dotProduct(faceNormal(firstFace) + faceNormal(secondFace),
                    faceNormal(merged))
                <= 0.0)
                continue;

            existingFaces.insert(canonicalFace(merged));
            replacedFaces.insert({ firstFaceIndex, merged });
            removedFaces.insert(secondFaceIndex);
            if (heir != middle)
                m_remeshedVertices[heir] = m_remeshedVertices[middle];
            touchedVertices.insert(merged.begin(), merged.end());
            touchedVertices.insert(middle);
            mergedVertices.insert(merged.begin(), merged.end());
            ++roundMergeNum;
        }

        if (0 == roundMergeNum)
            break;

        std::vector<std::vector<size_t>> rewritten;
        rewritten.reserve(m_remeshedPolygons.size() - roundMergeNum);
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            if (removedFaces.end() != removedFaces.find(faceIndex))
                continue;
            const auto& findReplaced = replacedFaces.find(faceIndex);
            if (replacedFaces.end() != findReplaced) {
                rewritten.push_back(findReplaced->second);
                continue;
            }
            rewritten.push_back(m_remeshedPolygons[faceIndex]);
        }
        m_remeshedPolygons = std::move(rewritten);
        mergeNum += roundMergeNum;
    }

    if (0 == mergeNum)
        return;

    std::map<size_t, size_t> oldToNew;
    std::vector<Vector3> compactedVertices;
    for (const auto& face : m_remeshedPolygons) {
        for (const auto vertex : face) {
            if (oldToNew.end() != oldToNew.find(vertex))
                continue;
            oldToNew[vertex] = compactedVertices.size();
            compactedVertices.push_back(m_remeshedVertices[vertex]);
        }
    }
    for (auto& face : m_remeshedPolygons) {
        for (auto& vertex : face)
            vertex = oldToNew.at(vertex);
    }
    m_remeshedVertices = std::move(compactedVertices);
    std::unordered_set<size_t> compactedMergedVertices;
    for (const auto& vertex : mergedVertices) {
        const auto& findNew = oldToNew.find(vertex);
        if (oldToNew.end() != findNew)
            compactedMergedVertices.insert(findNew->second);
    }

    ENGINE_LOG << "Merge double shared edge quads:" << mergeNum << std::endl;
    rebuildHalfEdges();

    smoothAroundVertices(compactedMergedVertices, 3, 5);
}

void QuadExtractor::mergeThreeAndFiveValenceTriangles()
{
    if (m_remeshedVertices.empty() || m_remeshedPolygons.empty())
        return;

    using Edge = std::pair<size_t, size_t>;
    const auto edgeOf = [](size_t a, size_t b) {
        return std::make_pair(std::min(a, b), std::max(a, b));
    };
    const auto hasRepeatedVertex = [](const std::vector<size_t>& face) {
        std::unordered_set<size_t> vertices(face.begin(), face.end());
        return vertices.size() != face.size();
    };
    const auto canonicalFace = [](const std::vector<size_t>& face) {
        std::vector<size_t> best;
        std::vector<size_t> reversed(face.rbegin(), face.rend());
        for (const std::vector<size_t>* winding : {
                 &face, static_cast<const std::vector<size_t>*>(&reversed) }) {
            for (size_t start = 0; start < winding->size(); ++start) {
                std::vector<size_t> candidate;
                candidate.reserve(winding->size());
                for (size_t i = 0; i < winding->size(); ++i)
                    candidate.push_back((*winding)[(start + i) % winding->size()]);
                if (best.empty() || candidate < best)
                    best = std::move(candidate);
            }
        }
        return best;
    };
    const size_t noVertex = std::numeric_limits<size_t>::max();
    Vector3 addedPosition;
    size_t addedVertex = noVertex;
    const auto positionOf = [&](size_t vertex) {
        return vertex == addedVertex ? addedPosition : m_remeshedVertices[vertex];
    };
    const auto faceNormal = [&](const std::vector<size_t>& face) {
        Vector3 normal;
        const auto origin = positionOf(face[0]);
        for (size_t i = 1; i + 1 < face.size(); ++i) {
            normal += Vector3::crossProduct(positionOf(face[i]) - origin,
                positionOf(face[i + 1]) - origin);
        }
        return normal;
    };
    const auto valenceScore = [](size_t valence) {
        return valence > 4 ? (int)(valence - 4) : (int)(4 - valence);
    };
    const size_t minValence = 3;

    size_t mergeNum = 0;
    std::unordered_set<size_t> mergedVertices;
    for (;;) {
        std::map<Edge, std::vector<size_t>> edgeFaces;
        std::unordered_map<size_t, std::unordered_set<size_t>> vertexNeighbors;
        std::unordered_map<size_t, std::vector<size_t>> vertexFaces;
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            const auto& face = m_remeshedPolygons[faceIndex];
            for (size_t i = 0; i < face.size(); ++i) {
                const size_t j = (i + 1) % face.size();
                edgeFaces[edgeOf(face[i], face[j])].push_back(faceIndex);
                vertexNeighbors[face[i]].insert(face[j]);
                vertexNeighbors[face[j]].insert(face[i]);
            }
            for (const auto& vertex : face)
                vertexFaces[vertex].push_back(faceIndex);
        }

        std::unordered_set<size_t> borderVertices;
        for (const auto& it : edgeFaces) {
            if (2 == it.second.size())
                continue;
            borderVertices.insert(it.first.first);
            borderVertices.insert(it.first.second);
        }

        const auto fanAround = [&](size_t vertex, std::vector<size_t>* fan) {
            fan->clear();
            const auto& findFaces = vertexFaces.find(vertex);
            if (vertexFaces.end() == findFaces || findFaces->second.empty())
                return false;
            const size_t startFace = findFaces->second.front();
            size_t currentFace = startFace;
            for (;;) {
                fan->push_back(currentFace);
                if (fan->size() > findFaces->second.size())
                    return false;
                const auto& face = m_remeshedPolygons[currentFace];
                size_t at = face.size();
                for (size_t i = 0; i < face.size(); ++i) {
                    if (vertex == face[i]) {
                        at = i;
                        break;
                    }
                }
                if (at >= face.size())
                    return false;
                const auto& incident = edgeFaces[edgeOf(vertex, face[(at + 1) % face.size()])];
                if (2 != incident.size())
                    return false;
                currentFace = incident[0] == currentFace ? incident[1] : incident[0];
                if (currentFace == startFace)
                    break;
            }
            return fan->size() == findFaces->second.size();
        };

        const auto countTriangles = [&](const std::vector<size_t>& fan, size_t* triangleNum) {
            *triangleNum = 0;
            for (const auto& faceIndex : fan) {
                const auto& face = m_remeshedPolygons[faceIndex];
                if (hasRepeatedVertex(face))
                    return false;
                if (3 == face.size())
                    ++(*triangleNum);
                else if (4 != face.size())
                    return false;
            }
            return true;
        };

        std::set<std::vector<size_t>> existingFaces;
        for (const auto& face : m_remeshedPolygons)
            existingFaces.insert(canonicalFace(face));

        std::unordered_set<size_t> touchedVertices;
        std::unordered_map<size_t, std::vector<size_t>> replacedFaces;
        std::unordered_set<size_t> removedFaces;
        size_t roundMergeNum = 0;
        for (const auto& it : edgeFaces) {
            if (2 != it.second.size())
                continue;

            size_t three = it.first.first;
            size_t five = it.first.second;
            if (3 != vertexNeighbors[three].size())
                std::swap(three, five);
            if (3 != vertexNeighbors[three].size()
                || 5 != vertexNeighbors[five].size())
                continue;
            if (borderVertices.end() != borderVertices.find(three)
                || borderVertices.end() != borderVertices.find(five))
                continue;

            std::vector<size_t> threeFan;
            std::vector<size_t> fiveFan;
            if (!fanAround(three, &threeFan) || 3 != threeFan.size())
                continue;
            if (!fanAround(five, &fiveFan) || 5 != fiveFan.size())
                continue;
            size_t threeTriangleNum = 0;
            size_t fiveTriangleNum = 0;
            if (!countTriangles(threeFan, &threeTriangleNum)
                || !countTriangles(fiveFan, &fiveTriangleNum))
                continue;
            if (1 != threeTriangleNum || 1 != fiveTriangleNum)
                continue;

            const std::unordered_set<size_t> sharedFaces(it.second.begin(), it.second.end());
            size_t sharedAt = fiveFan.size();
            for (size_t i = 0; i < fiveFan.size(); ++i) {
                if (sharedFaces.end() != sharedFaces.find(fiveFan[i])
                    && sharedFaces.end() != sharedFaces.find(fiveFan[(i + 1) % fiveFan.size()])) {
                    sharedAt = i;
                    break;
                }
            }
            if (sharedAt >= fiveFan.size())
                continue;
            const size_t triangleFace = fiveFan[(sharedAt + 3) % fiveFan.size()];
            if (3 != m_remeshedPolygons[triangleFace].size())
                continue;

            int bestScore = 0;
            std::vector<std::vector<size_t>> bestQuads;
            std::vector<size_t> bestRun;
            std::vector<size_t> bestOctagon;
            Vector3 bestPosition;
            for (size_t direction = 0; direction < 2; ++direction) {
                const size_t middleFace = fiveFan[(sharedAt + (0 == direction ? 2 : 4)) % fiveFan.size()];
                if (4 != m_remeshedPolygons[middleFace].size())
                    continue;
                std::vector<size_t> run(threeFan);
                run.push_back(middleFace);
                run.push_back(triangleFace);

                std::set<std::pair<size_t, size_t>> directedEdges;
                for (const auto& faceIndex : run) {
                    const auto& face = m_remeshedPolygons[faceIndex];
                    for (size_t i = 0; i < face.size(); ++i)
                        directedEdges.insert({ face[i], face[(i + 1) % face.size()] });
                }
                std::unordered_map<size_t, size_t> boundaryNext;
                std::vector<Edge> buriedEdges;
                bool simpleBoundary = true;
                for (const auto& directedEdge : directedEdges) {
                    if (directedEdges.end() != directedEdges.find({ directedEdge.second, directedEdge.first })) {
                        if (directedEdge.first < directedEdge.second)
                            buriedEdges.push_back(edgeOf(directedEdge.first, directedEdge.second));
                        continue;
                    }
                    if (!boundaryNext.insert({ directedEdge.first, directedEdge.second }).second) {
                        simpleBoundary = false;
                        break;
                    }
                }
                if (!simpleBoundary || 8 != boundaryNext.size() || 5 != buriedEdges.size())
                    continue;
                bool buriedAtDefect = true;
                std::unordered_map<size_t, size_t> buriedCounts;
                for (const auto& buried : buriedEdges) {
                    if (three != buried.first && three != buried.second
                        && five != buried.first && five != buried.second) {
                        buriedAtDefect = false;
                        break;
                    }
                    ++buriedCounts[buried.first];
                    ++buriedCounts[buried.second];
                }
                if (!buriedAtDefect || 3 != buriedCounts[three])
                    continue;

                std::vector<size_t> octagon;
                octagon.reserve(8);
                size_t walk = five;
                for (size_t i = 0; i < 8; ++i) {
                    octagon.push_back(walk);
                    const auto& findNext = boundaryNext.find(walk);
                    if (boundaryNext.end() == findNext)
                        break;
                    walk = findNext->second;
                }
                if (8 != octagon.size() || walk != five || hasRepeatedVertex(octagon))
                    continue;
                bool touched = false;
                for (const auto& corner : octagon) {
                    if (touchedVertices.end() != touchedVertices.find(corner)) {
                        touched = true;
                        break;
                    }
                }
                if (touched || touchedVertices.end() != touchedVertices.find(three))
                    continue;

                int newScore = 0;
                bool lopsided = false;
                for (size_t i = 0; i < 8 && !lopsided; ++i) {
                    const size_t valence = vertexNeighbors[octagon[i]].size()
                        - buriedCounts[octagon[i]] + (0 == i % 2 ? 1 : 0);
                    if (valence < minValence)
                        lopsided = true;
                    newScore += valenceScore(valence);
                }
                if (lopsided)
                    continue;
                int oldScore = valenceScore(vertexNeighbors[three].size());
                for (const auto& corner : octagon)
                    oldScore += valenceScore(vertexNeighbors[corner].size());
                if (newScore > oldScore)
                    continue;
                if (!bestQuads.empty() && newScore >= bestScore)
                    continue;

                addedVertex = m_remeshedVertices.size();
                addedPosition = Vector3();
                for (size_t i = 0; i < 8; i += 2)
                    addedPosition += m_remeshedVertices[octagon[i]];
                addedPosition /= 4.0;

                std::vector<std::vector<size_t>> quads;
                quads.reserve(4);
                for (size_t i = 0; i < 8; i += 2) {
                    quads.push_back({ octagon[i], octagon[(i + 1) % 8],
                        octagon[(i + 2) % 8], addedVertex });
                }

                Vector3 oldNormal;
                for (const auto& faceIndex : run)
                    oldNormal += faceNormal(m_remeshedPolygons[faceIndex]);
                bool shaped = true;
                for (const auto& quad : quads) {
                    if (Vector3::dotProduct(oldNormal, faceNormal(quad)) <= 0.0
                        || existingFaces.end() != existingFaces.find(canonicalFace(quad))) {
                        shaped = false;
                        break;
                    }
                }
                addedVertex = noVertex;
                if (!shaped)
                    continue;

                bestScore = newScore;
                bestQuads = std::move(quads);
                bestRun = std::move(run);
                bestOctagon = std::move(octagon);
                bestPosition = addedPosition;
            }
            if (bestQuads.empty())
                continue;

            addedVertex = m_remeshedVertices.size();
            m_remeshedVertices.push_back(bestPosition);
            for (const auto& quad : bestQuads)
                existingFaces.insert(canonicalFace(quad));
            for (size_t i = 0; i < bestRun.size(); ++i) {
                if (i < bestQuads.size())
                    replacedFaces.insert({ bestRun[i], bestQuads[i] });
                else
                    removedFaces.insert(bestRun[i]);
            }
            touchedVertices.insert(bestOctagon.begin(), bestOctagon.end());
            touchedVertices.insert(three);
            mergedVertices.insert(bestOctagon.begin(), bestOctagon.end());
            mergedVertices.insert(addedVertex);
            addedVertex = noVertex;
            ++roundMergeNum;
        }

        if (0 == roundMergeNum)
            break;

        std::vector<std::vector<size_t>> rewritten;
        rewritten.reserve(m_remeshedPolygons.size() - removedFaces.size());
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            if (removedFaces.end() != removedFaces.find(faceIndex))
                continue;
            const auto& findReplaced = replacedFaces.find(faceIndex);
            if (replacedFaces.end() != findReplaced) {
                rewritten.push_back(findReplaced->second);
                continue;
            }
            rewritten.push_back(m_remeshedPolygons[faceIndex]);
        }
        m_remeshedPolygons = std::move(rewritten);
        mergeNum += roundMergeNum;
    }

    if (0 == mergeNum)
        return;

    std::map<size_t, size_t> oldToNew;
    std::vector<Vector3> compactedVertices;
    for (const auto& face : m_remeshedPolygons) {
        for (const auto vertex : face) {
            if (oldToNew.end() != oldToNew.find(vertex))
                continue;
            oldToNew[vertex] = compactedVertices.size();
            compactedVertices.push_back(m_remeshedVertices[vertex]);
        }
    }
    for (auto& face : m_remeshedPolygons) {
        for (auto& vertex : face)
            vertex = oldToNew.at(vertex);
    }
    m_remeshedVertices = std::move(compactedVertices);
    std::unordered_set<size_t> compactedMergedVertices;
    for (const auto& vertex : mergedVertices) {
        const auto& findNew = oldToNew.find(vertex);
        if (oldToNew.end() != findNew)
            compactedMergedVertices.insert(findNew->second);
    }

    ENGINE_LOG << "Merge three and five valence triangles:" << mergeNum << std::endl;
    rebuildHalfEdges();

    smoothAroundVertices(compactedMergedVertices, 3, 5);
}

void QuadExtractor::collapseThreeValenceCorners()
{
    if (m_remeshedVertices.empty() || m_remeshedPolygons.empty())
        return;

    using Edge = std::pair<size_t, size_t>;
    const auto edgeOf = [](size_t a, size_t b) {
        return std::make_pair(std::min(a, b), std::max(a, b));
    };
    const auto hasRepeatedVertex = [](const std::vector<size_t>& face) {
        std::unordered_set<size_t> vertices(face.begin(), face.end());
        return vertices.size() != face.size();
    };
    const auto canonicalFace = [](const std::vector<size_t>& face) {
        std::vector<size_t> best;
        std::vector<size_t> reversed(face.rbegin(), face.rend());
        for (const std::vector<size_t>* winding : {
                 &face, static_cast<const std::vector<size_t>*>(&reversed) }) {
            for (size_t start = 0; start < winding->size(); ++start) {
                std::vector<size_t> candidate;
                candidate.reserve(winding->size());
                for (size_t i = 0; i < winding->size(); ++i)
                    candidate.push_back((*winding)[(start + i) % winding->size()]);
                if (best.empty() || candidate < best)
                    best = std::move(candidate);
            }
        }
        return best;
    };
    const size_t noVertex = std::numeric_limits<size_t>::max();
    Vector3 addedPosition;
    size_t addedVertex = noVertex;
    const auto positionOf = [&](size_t vertex) {
        return vertex == addedVertex ? addedPosition : m_remeshedVertices[vertex];
    };
    const auto faceNormal = [&](const std::vector<size_t>& face) {
        Vector3 normal;
        const auto origin = positionOf(face[0]);
        for (size_t i = 1; i + 1 < face.size(); ++i) {
            normal += Vector3::crossProduct(positionOf(face[i]) - origin,
                positionOf(face[i + 1]) - origin);
        }
        return normal;
    };
    const size_t minSideValence = 5;

    size_t collapseCount = 0;
    std::unordered_set<size_t> collapsedVertices;
    for (;;) {
        std::map<Edge, std::vector<size_t>> edgeFaces;
        std::unordered_map<size_t, std::unordered_set<size_t>> vertexNeighbors;
        std::unordered_map<size_t, std::vector<size_t>> vertexFaces;
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            const auto& face = m_remeshedPolygons[faceIndex];
            for (size_t i = 0; i < face.size(); ++i) {
                const size_t j = (i + 1) % face.size();
                edgeFaces[edgeOf(face[i], face[j])].push_back(faceIndex);
                vertexNeighbors[face[i]].insert(face[j]);
                vertexNeighbors[face[j]].insert(face[i]);
            }
            for (const auto& vertex : face)
                vertexFaces[vertex].push_back(faceIndex);
        }

        std::unordered_set<size_t> borderVertices;
        for (const auto& it : edgeFaces) {
            if (2 == it.second.size())
                continue;
            borderVertices.insert(it.first.first);
            borderVertices.insert(it.first.second);
        }

        std::unordered_set<size_t> touchedVertices;
        std::unordered_map<size_t, std::vector<size_t>> replacedFaces;
        std::unordered_set<size_t> removedFaces;
        size_t roundCollapseCount = 0;
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            const auto& quad = m_remeshedPolygons[faceIndex];
            if (4 != quad.size() || hasRepeatedVertex(quad))
                continue;
            bool onBorder = false;
            for (const auto& vertex : quad) {
                if (borderVertices.end() != borderVertices.find(vertex)) {
                    onBorder = true;
                    break;
                }
            }
            if (onBorder)
                continue;
            for (size_t i = 0; i < 4; ++i) {
                const size_t corner = quad[i];
                const size_t leftSide = quad[(i + 1) % 4];
                const size_t opposite = quad[(i + 2) % 4];
                const size_t rightSide = quad[(i + 3) % 4];
                if (3 != vertexNeighbors[corner].size())
                    continue;
                if (3 != vertexFaces[corner].size())
                    continue;
                if (vertexNeighbors[leftSide].size() < minSideValence
                    || vertexNeighbors[rightSide].size() < minSideValence)
                    continue;
                if (vertexNeighbors[corner].end() != vertexNeighbors[corner].find(opposite))
                    continue;
                size_t sharedNum = 0;
                for (const auto& neighbor : vertexNeighbors[corner]) {
                    if (vertexNeighbors[opposite].end() != vertexNeighbors[opposite].find(neighbor))
                        ++sharedNum;
                }
                if (2 != sharedNum)
                    continue;

                std::vector<size_t> affectedFaces(vertexFaces[corner]);
                affectedFaces.insert(affectedFaces.end(),
                    vertexFaces[opposite].begin(), vertexFaces[opposite].end());
                std::sort(affectedFaces.begin(), affectedFaces.end());
                affectedFaces.erase(std::unique(affectedFaces.begin(), affectedFaces.end()),
                    affectedFaces.end());
                bool touched = false;
                for (const auto& affected : affectedFaces) {
                    for (const auto& vertex : m_remeshedPolygons[affected]) {
                        if (touchedVertices.end() != touchedVertices.find(vertex)) {
                            touched = true;
                            break;
                        }
                    }
                    if (touched)
                        break;
                }
                if (touched)
                    continue;

                addedVertex = m_remeshedVertices.size();
                addedPosition = (m_remeshedVertices[corner] + m_remeshedVertices[opposite]) * 0.5;

                std::vector<std::vector<size_t>> rewritten;
                rewritten.reserve(affectedFaces.size());
                bool valid = true;
                for (const auto& affected : affectedFaces) {
                    if (faceIndex == affected)
                        continue;
                    const auto& face = m_remeshedPolygons[affected];
                    std::vector<size_t> candidate;
                    candidate.reserve(face.size());
                    for (const auto& vertex : face) {
                        const size_t rewrittenVertex = corner == vertex || opposite == vertex
                            ? addedVertex
                            : vertex;
                        if (candidate.empty() || candidate.back() != rewrittenVertex)
                            candidate.push_back(rewrittenVertex);
                    }
                    if (candidate.size() > 1 && candidate.front() == candidate.back())
                        candidate.pop_back();
                    if (candidate.size() != face.size() || hasRepeatedVertex(candidate)) {
                        valid = false;
                        break;
                    }
                    if (Vector3::dotProduct(faceNormal(face), faceNormal(candidate)) <= 0.0) {
                        valid = false;
                        break;
                    }
                    rewritten.push_back(std::move(candidate));
                }
                if (valid) {
                    std::set<std::vector<size_t>> uniqueFaces;
                    std::map<Edge, size_t> addedEdgeCounts;
                    for (const auto& face : rewritten) {
                        if (!uniqueFaces.insert(canonicalFace(face)).second) {
                            valid = false;
                            break;
                        }
                        for (size_t j = 0; j < face.size() && valid; ++j) {
                            const Edge edge = edgeOf(face[j], face[(j + 1) % face.size()]);
                            if (addedVertex != edge.first && addedVertex != edge.second)
                                continue;
                            if (++addedEdgeCounts[edge] > 2)
                                valid = false;
                        }
                        if (!valid)
                            break;
                    }
                }
                if (!valid) {
                    addedVertex = noVertex;
                    continue;
                }

                m_remeshedVertices.push_back(addedPosition);
                removedFaces.insert(faceIndex);
                size_t rewrittenIndex = 0;
                for (const auto& affected : affectedFaces) {
                    if (faceIndex == affected)
                        continue;
                    for (const auto& vertex : m_remeshedPolygons[affected])
                        touchedVertices.insert(vertex);
                    replacedFaces.insert({ affected, std::move(rewritten[rewrittenIndex++]) });
                }
                for (const auto& vertex : quad)
                    touchedVertices.insert(vertex);
                collapsedVertices.insert(addedVertex);
                collapsedVertices.insert(leftSide);
                collapsedVertices.insert(rightSide);
                addedVertex = noVertex;
                ++roundCollapseCount;
                break;
            }
        }

        if (0 == roundCollapseCount)
            break;

        std::vector<std::vector<size_t>> rewritten;
        rewritten.reserve(m_remeshedPolygons.size() - removedFaces.size());
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            if (removedFaces.end() != removedFaces.find(faceIndex))
                continue;
            const auto& findReplaced = replacedFaces.find(faceIndex);
            if (replacedFaces.end() != findReplaced) {
                rewritten.push_back(findReplaced->second);
                continue;
            }
            rewritten.push_back(m_remeshedPolygons[faceIndex]);
        }
        m_remeshedPolygons = std::move(rewritten);
        collapseCount += roundCollapseCount;
    }

    if (0 == collapseCount)
        return;

    std::map<size_t, size_t> oldToNew;
    std::vector<Vector3> compactedVertices;
    for (const auto& face : m_remeshedPolygons) {
        for (const auto vertex : face) {
            if (oldToNew.end() != oldToNew.find(vertex))
                continue;
            oldToNew[vertex] = compactedVertices.size();
            compactedVertices.push_back(m_remeshedVertices[vertex]);
        }
    }
    for (auto& face : m_remeshedPolygons) {
        for (auto& vertex : face)
            vertex = oldToNew.at(vertex);
    }
    m_remeshedVertices = std::move(compactedVertices);
    std::unordered_set<size_t> compactedCollapsedVertices;
    for (const auto& vertex : collapsedVertices) {
        const auto& findNew = oldToNew.find(vertex);
        if (oldToNew.end() != findNew)
            compactedCollapsedVertices.insert(findNew->second);
    }

    ENGINE_LOG << "Collapse three valence corners:" << collapseCount << std::endl;
    rebuildHalfEdges();

    smoothAroundVertices(compactedCollapsedVertices, 3, 5);
}

void QuadExtractor::splitHighValenceTriangleFans()
{
    if (m_remeshedVertices.empty() || m_remeshedPolygons.empty())
        return;

    using Edge = std::pair<size_t, size_t>;
    const auto edgeOf = [](size_t a, size_t b) {
        return std::make_pair(std::min(a, b), std::max(a, b));
    };
    const auto hasRepeatedVertex = [](const std::vector<size_t>& face) {
        std::unordered_set<size_t> vertices(face.begin(), face.end());
        return vertices.size() != face.size();
    };
    const size_t noVertex = std::numeric_limits<size_t>::max();
    Vector3 addedPosition;
    size_t addedVertex = noVertex;
    const auto positionOf = [&](size_t vertex) {
        return vertex == addedVertex ? addedPosition : m_remeshedVertices[vertex];
    };
    const auto faceNormal = [&](const std::vector<size_t>& face) {
        Vector3 normal;
        const auto origin = positionOf(face[0]);
        for (size_t i = 1; i + 1 < face.size(); ++i) {
            normal += Vector3::crossProduct(positionOf(face[i]) - origin,
                positionOf(face[i + 1]) - origin);
        }
        return normal;
    };
    const auto valenceScore = [](size_t valence) {
        return valence > 4 ? (int)(valence - 4) : (int)(4 - valence);
    };
    const size_t minValence = 3;
    const size_t minFanValence = 5;
    const int trianglePayment = 2;

    size_t splitNum = 0;
    std::unordered_set<size_t> splitVertices;
    for (;;) {
        std::map<Edge, std::vector<size_t>> edgeFaces;
        std::unordered_map<size_t, std::unordered_set<size_t>> vertexNeighbors;
        std::unordered_map<size_t, std::vector<size_t>> vertexFaces;
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            const auto& face = m_remeshedPolygons[faceIndex];
            for (size_t i = 0; i < face.size(); ++i) {
                const size_t j = (i + 1) % face.size();
                edgeFaces[edgeOf(face[i], face[j])].push_back(faceIndex);
                vertexNeighbors[face[i]].insert(face[j]);
                vertexNeighbors[face[j]].insert(face[i]);
            }
            for (const auto& vertex : face)
                vertexFaces[vertex].push_back(faceIndex);
        }

        std::unordered_set<size_t> borderVertices;
        for (const auto& it : edgeFaces) {
            if (2 == it.second.size())
                continue;
            borderVertices.insert(it.first.first);
            borderVertices.insert(it.first.second);
        }

        const auto fanAround = [&](size_t vertex, std::vector<size_t>* fan) {
            fan->clear();
            const auto& findFaces = vertexFaces.find(vertex);
            if (vertexFaces.end() == findFaces || findFaces->second.empty())
                return false;
            const size_t startFace = findFaces->second.front();
            size_t currentFace = startFace;
            for (;;) {
                fan->push_back(currentFace);
                if (fan->size() > findFaces->second.size())
                    return false;
                const auto& face = m_remeshedPolygons[currentFace];
                size_t at = face.size();
                for (size_t i = 0; i < face.size(); ++i) {
                    if (vertex == face[i]) {
                        at = i;
                        break;
                    }
                }
                if (at >= face.size())
                    return false;
                const auto& incident = edgeFaces[edgeOf(vertex, face[(at + 1) % face.size()])];
                if (2 != incident.size())
                    return false;
                currentFace = incident[0] == currentFace ? incident[1] : incident[0];
                if (currentFace == startFace)
                    break;
            }
            return fan->size() == findFaces->second.size();
        };

        std::unordered_set<size_t> touchedVertices;
        size_t roundSplitNum = 0;
        std::set<size_t> fanVertices;
        for (const auto& it : vertexNeighbors) {
            if (it.second.size() >= minFanValence)
                fanVertices.insert(it.first);
        }
        for (const auto& vertex : fanVertices) {
            if (touchedVertices.end() != touchedVertices.find(vertex)
                || borderVertices.end() != borderVertices.find(vertex))
                continue;
            std::vector<size_t> fan;
            if (!fanAround(vertex, &fan) || fan.size() != vertexNeighbors[vertex].size())
                continue;

            int bestScore = 0;
            std::vector<std::vector<size_t>> bestQuads;
            std::vector<size_t> bestRun;
            std::vector<size_t> bestOctagon;
            Vector3 bestPosition;
            for (size_t runStart = 0; runStart < fan.size(); ++runStart) {
                const size_t oddSize = m_remeshedPolygons[fan[runStart]].size();
                if (3 != oddSize && 4 != oddSize)
                    continue;
                const size_t evenSize = 3 == oddSize ? 4 : 3;
                std::vector<size_t> run;
                run.reserve(4);
                for (size_t i = 0; i < 4; ++i) {
                    const size_t faceIndex = fan[(runStart + i) % fan.size()];
                    const auto& face = m_remeshedPolygons[faceIndex];
                    if (face.size() != (0 == i % 2 ? oddSize : evenSize)
                        || hasRepeatedVertex(face))
                        break;
                    run.push_back(faceIndex);
                }
                if (4 != run.size())
                    continue;

                std::set<std::pair<size_t, size_t>> directedEdges;
                for (const auto& faceIndex : run) {
                    const auto& face = m_remeshedPolygons[faceIndex];
                    for (size_t i = 0; i < face.size(); ++i)
                        directedEdges.insert({ face[i], face[(i + 1) % face.size()] });
                }
                std::unordered_map<size_t, size_t> boundaryNext;
                std::vector<Edge> buriedEdges;
                bool simpleBoundary = true;
                for (const auto& directedEdge : directedEdges) {
                    if (directedEdges.end() != directedEdges.find({ directedEdge.second, directedEdge.first })) {
                        if (directedEdge.first < directedEdge.second)
                            buriedEdges.push_back(edgeOf(directedEdge.first, directedEdge.second));
                        continue;
                    }
                    if (!boundaryNext.insert({ directedEdge.first, directedEdge.second }).second) {
                        simpleBoundary = false;
                        break;
                    }
                }
                if (!simpleBoundary || 8 != boundaryNext.size() || 3 != buriedEdges.size())
                    continue;
                bool buriedAtFanVertex = true;
                std::unordered_map<size_t, size_t> buriedCounts;
                for (const auto& buried : buriedEdges) {
                    if (vertex != buried.first && vertex != buried.second) {
                        buriedAtFanVertex = false;
                        break;
                    }
                    ++buriedCounts[buried.first];
                    ++buriedCounts[buried.second];
                }
                if (!buriedAtFanVertex)
                    continue;

                std::vector<size_t> octagon;
                octagon.reserve(8);
                size_t walk = vertex;
                for (size_t i = 0; i < 8; ++i) {
                    octagon.push_back(walk);
                    const auto& findNext = boundaryNext.find(walk);
                    if (boundaryNext.end() == findNext)
                        break;
                    walk = findNext->second;
                }
                if (8 != octagon.size() || walk != vertex || hasRepeatedVertex(octagon))
                    continue;
                const size_t brokenAt = octagon[4];
                if (buriedEdges.end() == std::find(buriedEdges.begin(), buriedEdges.end(), edgeOf(vertex, brokenAt)))
                    continue;
                bool touched = false;
                for (const auto& corner : octagon) {
                    if (touchedVertices.end() != touchedVertices.find(corner)) {
                        touched = true;
                        break;
                    }
                }
                if (touched)
                    continue;

                int newScore = 0;
                bool lopsided = false;
                for (size_t i = 0; i < 8 && !lopsided; ++i) {
                    const size_t valence = vertexNeighbors[octagon[i]].size()
                        - buriedCounts[octagon[i]] + (0 == i % 2 ? 1 : 0);
                    if (valence < minValence)
                        lopsided = true;
                    newScore += valenceScore(valence);
                }
                if (lopsided)
                    continue;
                int oldScore = trianglePayment;
                for (const auto& corner : octagon)
                    oldScore += valenceScore(vertexNeighbors[corner].size());
                if (newScore > oldScore)
                    continue;
                if (!bestQuads.empty() && newScore >= bestScore)
                    continue;

                addedVertex = m_remeshedVertices.size();
                addedPosition = (m_remeshedVertices[vertex] + m_remeshedVertices[brokenAt]) * 0.5;

                std::vector<std::vector<size_t>> quads;
                quads.reserve(4);
                for (size_t i = 0; i < 8; i += 2) {
                    quads.push_back({ octagon[i], octagon[(i + 1) % 8],
                        octagon[(i + 2) % 8], addedVertex });
                }

                Vector3 oldNormal;
                for (const auto& faceIndex : run)
                    oldNormal += faceNormal(m_remeshedPolygons[faceIndex]);
                bool shaped = true;
                for (const auto& quad : quads) {
                    if (Vector3::dotProduct(oldNormal, faceNormal(quad)) <= 0.0) {
                        shaped = false;
                        break;
                    }
                }
                addedVertex = noVertex;
                if (!shaped)
                    continue;

                bestScore = newScore;
                bestQuads = std::move(quads);
                bestRun = std::move(run);
                bestOctagon = std::move(octagon);
                bestPosition = addedPosition;
            }
            if (bestQuads.empty())
                continue;

            splitVertices.insert(m_remeshedVertices.size());
            m_remeshedVertices.push_back(bestPosition);
            for (size_t i = 0; i < bestRun.size(); ++i)
                m_remeshedPolygons[bestRun[i]] = bestQuads[i];
            touchedVertices.insert(bestOctagon.begin(), bestOctagon.end());
            splitVertices.insert(bestOctagon.begin(), bestOctagon.end());
            ++roundSplitNum;
        }

        if (0 == roundSplitNum)
            break;
        splitNum += roundSplitNum;
    }

    if (0 == splitNum)
        return;

    ENGINE_LOG << "Split high valence triangle fans:" << splitNum << std::endl;
    rebuildHalfEdges();

    smoothAroundVertices(splitVertices, 3, 5);
}

void QuadExtractor::collapseThreeValenceEdgePairs()
{
    if (m_remeshedVertices.empty() || m_remeshedPolygons.empty())
        return;

    using Edge = std::pair<size_t, size_t>;
    const auto edgeOf = [](size_t a, size_t b) {
        return std::make_pair(std::min(a, b), std::max(a, b));
    };
    const auto hasRepeatedVertex = [](const std::vector<size_t>& face) {
        std::unordered_set<size_t> vertices(face.begin(), face.end());
        return vertices.size() != face.size();
    };
    const auto faceNormal = [this](const std::vector<size_t>& face) {
        Vector3 normal;
        const auto origin = m_remeshedVertices[face[0]];
        for (size_t i = 1; i + 1 < face.size(); ++i) {
            normal += Vector3::crossProduct(m_remeshedVertices[face[i]] - origin,
                m_remeshedVertices[face[i + 1]] - origin);
        }
        return normal;
    };
    const auto valenceScore = [](size_t valence) {
        return valence > 4 ? (int)(valence - 4) : (int)(4 - valence);
    };
    const auto cornerScore = [this](const std::vector<size_t>& quad) {
        double total = 0.0;
        for (size_t i = 0; i < quad.size(); ++i) {
            const size_t h = (i + quad.size() - 1) % quad.size();
            const size_t j = (i + 1) % quad.size();
            const auto left = (m_remeshedVertices[quad[h]] - m_remeshedVertices[quad[i]]).normalized();
            const auto right = (m_remeshedVertices[quad[j]] - m_remeshedVertices[quad[i]]).normalized();
            total += std::abs(Vector3::dotProduct(left, right));
        }
        return -total / quad.size();
    };
    const size_t minValence = 3;
    const size_t hexagonSize = 6;
    const size_t patchFaceNum = 4;
    const size_t patchBuriedEdgeNum = 5;

    size_t collapseCount = 0;
    std::unordered_set<size_t> collapsedVertices;
    for (;;) {
        std::map<Edge, std::vector<size_t>> edgeFaces;
        std::unordered_map<size_t, std::unordered_set<size_t>> vertexNeighbors;
        std::unordered_map<size_t, std::vector<size_t>> vertexFaces;
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            const auto& face = m_remeshedPolygons[faceIndex];
            for (size_t i = 0; i < face.size(); ++i) {
                const size_t j = (i + 1) % face.size();
                edgeFaces[edgeOf(face[i], face[j])].push_back(faceIndex);
                vertexNeighbors[face[i]].insert(face[j]);
                vertexNeighbors[face[j]].insert(face[i]);
            }
            for (const auto& vertex : face)
                vertexFaces[vertex].push_back(faceIndex);
        }

        std::unordered_set<size_t> borderVertices;
        for (const auto& it : edgeFaces) {
            if (2 == it.second.size())
                continue;
            borderVertices.insert(it.first.first);
            borderVertices.insert(it.first.second);
        }

        const auto flowScoreAt = [&](size_t vertex, const Vector3& direction,
                                     const std::unordered_set<size_t>& skipNeighbors) {
            double best = -1.0;
            bool found = false;
            for (const auto& neighbor : vertexNeighbors[vertex]) {
                if (skipNeighbors.end() != skipNeighbors.find(neighbor))
                    continue;
                const auto incoming = (m_remeshedVertices[vertex] - m_remeshedVertices[neighbor]).normalized();
                const double score = Vector3::dotProduct(incoming, direction);
                if (score > best)
                    best = score;
                found = true;
            }
            return found ? best : 0.0;
        };

        std::unordered_set<size_t> touchedVertices;
        std::unordered_set<size_t> removedFaces;
        std::vector<std::vector<size_t>> addedFaces;
        size_t roundCollapseCount = 0;
        for (const auto& it : edgeFaces) {
            if (2 != it.second.size())
                continue;
            const size_t first = it.first.first;
            const size_t second = it.first.second;
            if (3 != vertexNeighbors[first].size() || 3 != vertexNeighbors[second].size())
                continue;
            if (3 != vertexFaces[first].size() || 3 != vertexFaces[second].size())
                continue;

            std::vector<size_t> patchFaces(vertexFaces[first]);
            patchFaces.insert(patchFaces.end(),
                vertexFaces[second].begin(), vertexFaces[second].end());
            std::sort(patchFaces.begin(), patchFaces.end());
            patchFaces.erase(std::unique(patchFaces.begin(), patchFaces.end()), patchFaces.end());
            if (patchFaceNum != patchFaces.size())
                continue;
            bool usable = true;
            for (const auto& faceIndex : patchFaces) {
                const auto& face = m_remeshedPolygons[faceIndex];
                if (4 != face.size() || hasRepeatedVertex(face)) {
                    usable = false;
                    break;
                }
                for (const auto& vertex : face) {
                    if (borderVertices.end() != borderVertices.find(vertex)
                        || touchedVertices.end() != touchedVertices.find(vertex)) {
                        usable = false;
                        break;
                    }
                }
                if (!usable)
                    break;
            }
            if (!usable)
                continue;

            std::set<std::pair<size_t, size_t>> directedEdges;
            for (const auto& faceIndex : patchFaces) {
                const auto& face = m_remeshedPolygons[faceIndex];
                for (size_t i = 0; i < face.size(); ++i)
                    directedEdges.insert({ face[i], face[(i + 1) % face.size()] });
            }
            std::map<size_t, size_t> boundaryNext;
            std::unordered_map<size_t, size_t> buriedCounts;
            size_t buriedEdgeNum = 0;
            bool simpleBoundary = true;
            for (const auto& directedEdge : directedEdges) {
                if (directedEdges.end() != directedEdges.find({ directedEdge.second, directedEdge.first })) {
                    if (directedEdge.first < directedEdge.second) {
                        ++buriedEdgeNum;
                        ++buriedCounts[directedEdge.first];
                        ++buriedCounts[directedEdge.second];
                    }
                    continue;
                }
                if (!boundaryNext.insert({ directedEdge.first, directedEdge.second }).second) {
                    simpleBoundary = false;
                    break;
                }
            }
            if (!simpleBoundary || hexagonSize != boundaryNext.size()
                || patchBuriedEdgeNum != buriedEdgeNum)
                continue;

            std::vector<size_t> hexagon;
            hexagon.reserve(hexagonSize);
            const size_t start = boundaryNext.begin()->first;
            size_t walk = start;
            for (size_t i = 0; i < hexagonSize; ++i) {
                hexagon.push_back(walk);
                const auto& findNext = boundaryNext.find(walk);
                if (boundaryNext.end() == findNext)
                    break;
                walk = findNext->second;
            }
            if (hexagonSize != hexagon.size() || walk != start || hasRepeatedVertex(hexagon))
                continue;

            int oldScore = valenceScore(vertexNeighbors[first].size())
                + valenceScore(vertexNeighbors[second].size());
            for (const auto& corner : hexagon)
                oldScore += valenceScore(vertexNeighbors[corner].size());
            Vector3 oldNormal;
            for (const auto& faceIndex : patchFaces)
                oldNormal += faceNormal(m_remeshedPolygons[faceIndex]);

            // An embedded loop through the pair survives only as the diagonal that joins the two corners it
            // comes in by; any other way of closing the patch would take the loop apart.
            size_t heldCorners[2] = { hexagonSize, hexagonSize };
            const bool firstHeld = heldVertex(first), secondHeld = heldVertex(second);
            if (firstHeld || secondHeld) {
                size_t found = 0;
                bool through = firstHeld && secondHeld && heldEdge(first, second);
                for (size_t j = 0; j < hexagonSize && through; ++j) {
                    const size_t inner = vertexNeighbors[first].count(hexagon[j]) ? first
                        : vertexNeighbors[second].count(hexagon[j]) ? second : hexagonSize;
                    if (hexagonSize == inner || !heldEdge(inner, hexagon[j]))
                        continue;
                    if (found < 2)
                        heldCorners[found] = j;
                    ++found;
                }
                if (!through || 2 != found || heldCorners[1] != heldCorners[0] + hexagonSize / 2)
                    continue;
            }

            int bestScore = 0;
            double bestFlow = 0.0;
            std::vector<std::vector<size_t>> bestQuads;
            for (size_t i = 0; i < hexagonSize / 2; ++i) {
                const size_t across = i + hexagonSize / 2;
                const size_t corner = hexagon[i];
                const size_t opposite = hexagon[across];
                if (vertexNeighbors[corner].end() != vertexNeighbors[corner].find(opposite))
                    continue;
                if (hexagonSize != heldCorners[0] && i != heldCorners[0])
                    continue;

                int newScore = 0;
                bool lopsided = false;
                for (size_t j = 0; j < hexagonSize && !lopsided; ++j) {
                    const size_t valence = vertexNeighbors[hexagon[j]].size()
                        - buriedCounts[hexagon[j]] + (i == j || across == j ? 1 : 0);
                    if (valence < minValence)
                        lopsided = true;
                    newScore += valenceScore(valence);
                }
                if (lopsided || newScore > oldScore)
                    continue;

                std::vector<std::vector<size_t>> quads = {
                    { corner, hexagon[(i + 1) % hexagonSize],
                        hexagon[(i + 2) % hexagonSize], opposite },
                    { opposite, hexagon[(across + 1) % hexagonSize],
                        hexagon[(across + 2) % hexagonSize], corner }
                };
                bool folded = false;
                for (const auto& quad : quads) {
                    if (Vector3::dotProduct(oldNormal, faceNormal(quad)) <= 0.0) {
                        folded = true;
                        break;
                    }
                }
                if (folded)
                    continue;

                const auto span = m_remeshedVertices[opposite] - m_remeshedVertices[corner];
                const auto direction = span.normalized();
                const std::unordered_set<size_t> cornerSkip = {
                    hexagon[(i + 1) % hexagonSize],
                    hexagon[(i + hexagonSize - 1) % hexagonSize], first, second
                };
                const std::unordered_set<size_t> oppositeSkip = {
                    hexagon[(across + 1) % hexagonSize],
                    hexagon[(across + hexagonSize - 1) % hexagonSize], first, second
                };
                double newFlow = flowScoreAt(corner, direction, cornerSkip)
                    + flowScoreAt(opposite, -direction, oppositeSkip);
                for (const auto& quad : quads)
                    newFlow += cornerScore(quad);
                if (!bestQuads.empty()
                    && (newScore > bestScore
                        || (newScore == bestScore && newFlow <= bestFlow)))
                    continue;

                bestScore = newScore;
                bestFlow = newFlow;
                bestQuads = std::move(quads);
            }
            if (bestQuads.empty())
                continue;

            for (const auto& faceIndex : patchFaces) {
                removedFaces.insert(faceIndex);
                for (const auto& vertex : m_remeshedPolygons[faceIndex])
                    touchedVertices.insert(vertex);
            }
            for (auto& quad : bestQuads)
                addedFaces.push_back(std::move(quad));
            collapsedVertices.insert(hexagon.begin(), hexagon.end());
            ++roundCollapseCount;
        }

        if (0 == roundCollapseCount)
            break;

        std::vector<std::vector<size_t>> rewritten;
        rewritten.reserve(m_remeshedPolygons.size() - removedFaces.size() + addedFaces.size());
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            if (removedFaces.end() != removedFaces.find(faceIndex))
                continue;
            rewritten.push_back(m_remeshedPolygons[faceIndex]);
        }
        for (auto& face : addedFaces)
            rewritten.push_back(std::move(face));
        m_remeshedPolygons = std::move(rewritten);
        collapseCount += roundCollapseCount;
    }

    if (0 == collapseCount)
        return;

    std::map<size_t, size_t> oldToNew;
    std::vector<Vector3> compactedVertices;
    for (const auto& face : m_remeshedPolygons) {
        for (const auto vertex : face) {
            if (oldToNew.end() != oldToNew.find(vertex))
                continue;
            oldToNew[vertex] = compactedVertices.size();
            compactedVertices.push_back(m_remeshedVertices[vertex]);
        }
    }
    for (auto& face : m_remeshedPolygons) {
        for (auto& vertex : face)
            vertex = oldToNew.at(vertex);
    }
    m_remeshedVertices = std::move(compactedVertices);
    std::unordered_set<size_t> compactedCollapsedVertices;
    for (const auto& vertex : collapsedVertices) {
        const auto& findNew = oldToNew.find(vertex);
        if (oldToNew.end() != findNew)
            compactedCollapsedVertices.insert(findNew->second);
    }

    ENGINE_LOG << "Collapse three valence edge pairs:" << collapseCount << std::endl;
    rebuildHalfEdges();

    smoothAroundVertices(compactedCollapsedVertices, 3, 5);
}

void QuadExtractor::switchHighValenceEdges()
{
    if (m_remeshedVertices.empty() || m_remeshedPolygons.empty())
        return;

    using Edge = std::pair<size_t, size_t>;
    const auto edgeOf = [](size_t a, size_t b) {
        return std::make_pair(std::min(a, b), std::max(a, b));
    };
    const auto canonicalFace = [](const std::vector<size_t>& face) {
        std::vector<size_t> best;
        std::vector<size_t> reversed(face.rbegin(), face.rend());
        for (const std::vector<size_t>* winding : {
                 &face, static_cast<const std::vector<size_t>*>(&reversed) }) {
            for (size_t start = 0; start < winding->size(); ++start) {
                std::vector<size_t> candidate;
                candidate.reserve(winding->size());
                for (size_t i = 0; i < winding->size(); ++i)
                    candidate.push_back((*winding)[(start + i) % winding->size()]);
                if (best.empty() || candidate < best)
                    best = std::move(candidate);
            }
        }
        return best;
    };
    const auto findDirectedEdge = [](const std::vector<size_t>& face, size_t from, size_t to) {
        for (size_t i = 0; i < face.size(); ++i) {
            if (from == face[i] && to == face[(i + 1) % face.size()])
                return i;
        }
        return face.size();
    };
    const auto faceNormal = [&](const std::vector<size_t>& face) {
        Vector3 normal;
        for (size_t i = 1; i + 1 < face.size(); ++i) {
            normal += Vector3::crossProduct(
                m_remeshedVertices[face[i]] - m_remeshedVertices[face[0]],
                m_remeshedVertices[face[i + 1]] - m_remeshedVertices[face[0]]);
        }
        return normal;
    };
    const auto cornerScore = [&](const std::vector<size_t>& quad) {
        double total = 0.0;
        for (size_t i = 0; i < quad.size(); ++i) {
            size_t h = (i + quad.size() - 1) % quad.size();
            size_t j = (i + 1) % quad.size();
            auto left = (m_remeshedVertices[quad[h]] - m_remeshedVertices[quad[i]]).normalized();
            auto right = (m_remeshedVertices[quad[j]] - m_remeshedVertices[quad[i]]).normalized();
            total += std::abs(Vector3::dotProduct(left, right));
        }
        return -total / quad.size();
    };
    // How far a point is from the four neighbors a quad point wants
    const auto valenceScore = [](size_t valence) {
        return valence > 4 ? (int)(valence - 4) : (int)(4 - valence);
    };

    // Two quads sharing an edge make a hexagon with three diagonals, the shared
    // edge being one of them. Switching to another diagonal takes one neighbor
    // away from each end of the shared edge and hands one to each end of the new
    // diagonal, no point is added, removed or moved
    size_t switchNum = 0;
    std::unordered_set<size_t> switchedVertices;
    for (;;) {
        std::map<Edge, std::vector<size_t>> edgeFaces;
        std::unordered_map<size_t, std::unordered_set<size_t>> vertexNeighbors;
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            const auto& face = m_remeshedPolygons[faceIndex];
            for (size_t i = 0; i < face.size(); ++i) {
                const size_t j = (i + 1) % face.size();
                edgeFaces[edgeOf(face[i], face[j])].push_back(faceIndex);
                vertexNeighbors[face[i]].insert(face[j]);
                vertexNeighbors[face[j]].insert(face[i]);
            }
        }

        // Four neighbors is the wrong target on a border, leave those alone
        std::unordered_set<size_t> borderVertices;
        for (const auto& it : edgeFaces) {
            if (2 == it.second.size())
                continue;
            borderVertices.insert(it.first.first);
            borderVertices.insert(it.first.second);
        }

        std::set<std::vector<size_t>> existingFaces;
        for (const auto& face : m_remeshedPolygons)
            existingFaces.insert(canonicalFace(face));

        // A second switch reaching into the same hexagon would work off the face
        // indices and the valences the first one left behind
        std::unordered_set<size_t> touchedVertices;
        size_t roundSwitchNum = 0;
        for (const auto& it : edgeFaces) {
            if (2 != it.second.size())
                continue;

            const size_t a = it.first.first;
            const size_t b = it.first.second;
            const size_t aValence = vertexNeighbors[a].size();
            const size_t bValence = vertexNeighbors[b].size();
            if (aValence <= 4 || bValence <= 4)
                continue;
            if (borderVertices.end() != borderVertices.find(a)
                || borderVertices.end() != borderVertices.find(b))
                continue;
            // An edge of an embedded loop is not turned away from it.
            if (heldEdge(a, b))
                continue;

            size_t first = it.second[0];
            size_t second = it.second[1];
            if (4 != m_remeshedPolygons[first].size()
                || 4 != m_remeshedPolygons[second].size())
                continue;
            size_t firstEntry = findDirectedEdge(m_remeshedPolygons[first], a, b);
            if (firstEntry >= m_remeshedPolygons[first].size()) {
                std::swap(first, second);
                firstEntry = findDirectedEdge(m_remeshedPolygons[first], a, b);
            }
            const size_t secondEntry = findDirectedEdge(m_remeshedPolygons[second], b, a);
            if (firstEntry >= m_remeshedPolygons[first].size()
                || secondEntry >= m_remeshedPolygons[second].size())
                continue;

            // The hexagon runs b, c, d, a, e, f, keeping the winding of both quads
            const auto& firstFace = m_remeshedPolygons[first];
            const auto& secondFace = m_remeshedPolygons[second];
            const size_t c = firstFace[(firstEntry + 2) % 4];
            const size_t d = firstFace[(firstEntry + 3) % 4];
            const size_t e = secondFace[(secondEntry + 2) % 4];
            const size_t f = secondFace[(secondEntry + 3) % 4];
            const std::unordered_set<size_t> hexagon = { a, b, c, d, e, f };
            if (6 != hexagon.size())
                continue;
            bool touched = false;
            for (const auto& vertex : hexagon) {
                if (touchedVertices.end() != touchedVertices.find(vertex)) {
                    touched = true;
                    break;
                }
            }
            if (touched)
                continue;

            const Vector3 oldNormal = faceNormal(firstFace) + faceNormal(secondFace);
            const int oldValenceScore = valenceScore(aValence) + valenceScore(bValence);

            int bestGain = 0;
            double bestShape = 0.0;
            std::vector<size_t> bestFace1;
            std::vector<size_t> bestFace2;
            for (size_t candidate = 0; candidate < 2; ++candidate) {
                const size_t x = 0 == candidate ? c : d;
                const size_t y = 0 == candidate ? e : f;
                if (borderVertices.end() != borderVertices.find(x)
                    || borderVertices.end() != borderVertices.find(y))
                    continue;
                // The new diagonal would land on an edge which is already there
                if (vertexNeighbors[x].end() != vertexNeighbors[x].find(y))
                    continue;
                const size_t xValence = vertexNeighbors[x].size();
                const size_t yValence = vertexNeighbors[y].size();
                const int gain = oldValenceScore + valenceScore(xValence) + valenceScore(yValence)
                    - (valenceScore(aValence - 1) + valenceScore(bValence - 1)
                        + valenceScore(xValence + 1) + valenceScore(yValence + 1));
                if (gain <= 0)
                    continue;
                std::vector<size_t> face1 = 0 == candidate
                    ? std::vector<size_t> { c, d, a, e }
                    : std::vector<size_t> { d, a, e, f };
                std::vector<size_t> face2 = 0 == candidate
                    ? std::vector<size_t> { e, f, b, c }
                    : std::vector<size_t> { f, b, c, d };
                if (Vector3::dotProduct(oldNormal, faceNormal(face1)) <= 0.0
                    || Vector3::dotProduct(oldNormal, faceNormal(face2)) <= 0.0)
                    continue;
                if (existingFaces.end() != existingFaces.find(canonicalFace(face1))
                    || existingFaces.end() != existingFaces.find(canonicalFace(face2)))
                    continue;
                const double shape = cornerScore(face1) + cornerScore(face2);
                if (gain < bestGain || (gain == bestGain && shape <= bestShape))
                    continue;
                bestGain = gain;
                bestShape = shape;
                bestFace1 = std::move(face1);
                bestFace2 = std::move(face2);
            }
            if (bestFace1.empty())
                continue;

            existingFaces.erase(canonicalFace(firstFace));
            existingFaces.erase(canonicalFace(secondFace));
            existingFaces.insert(canonicalFace(bestFace1));
            existingFaces.insert(canonicalFace(bestFace2));
            m_remeshedPolygons[first] = std::move(bestFace1);
            m_remeshedPolygons[second] = std::move(bestFace2);
            touchedVertices.insert(hexagon.begin(), hexagon.end());
            switchedVertices.insert(hexagon.begin(), hexagon.end());
            ++roundSwitchNum;
        }

        if (0 == roundSwitchNum)
            break;
        switchNum += roundSwitchNum;
    }

    if (0 == switchNum)
        return;

    ENGINE_LOG << "Switch high valence edges:" << switchNum << std::endl;
    rebuildHalfEdges();

    // The switched quads kept their points, pull the reconnected patches back
    // into shape
    smoothAroundVertices(switchedVertices, 3, 5);
}

void QuadExtractor::smoothAroundVertices(const std::unordered_set<size_t>& seedVertices,
    size_t rings, size_t iterations)
{
    if (seedVertices.empty() || m_remeshedPolygons.empty())
        return;

    std::unordered_map<size_t, std::vector<size_t>> vertexFaces;
    for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
        for (const auto& vertex : m_remeshedPolygons[faceIndex])
            vertexFaces[vertex].push_back(faceIndex);
    }

    // Rings of faces grown from the seed points, the vertices sitting on the outer
    // border of the patch anchor the smoothing
    std::unordered_set<size_t> patchFaces;
    std::unordered_set<size_t> frontier;
    for (const auto& vertex : seedVertices) {
        if (vertexFaces.end() == vertexFaces.find(vertex))
            continue;
        frontier.insert(vertex);
    }
    for (size_t ring = 0; ring < rings && !frontier.empty(); ++ring) {
        std::unordered_set<size_t> nextFrontier;
        for (const auto& vertex : frontier) {
            for (const auto& faceIndex : vertexFaces[vertex]) {
                if (!patchFaces.insert(faceIndex).second)
                    continue;
                for (const auto& neighborVertex : m_remeshedPolygons[faceIndex])
                    nextFrontier.insert(neighborVertex);
            }
        }
        frontier = std::move(nextFrontier);
    }

    std::unordered_set<size_t> movableVertices;
    for (const auto& faceIndex : patchFaces) {
        for (const auto& vertex : m_remeshedPolygons[faceIndex])
            movableVertices.insert(vertex);
    }
    for (auto it = movableVertices.begin(); it != movableVertices.end();) {
        bool onPatchBorder = false;
        for (const auto& faceIndex : vertexFaces[*it]) {
            if (patchFaces.end() == patchFaces.find(faceIndex)) {
                onPatchBorder = true;
                break;
            }
        }
        if (onPatchBorder)
            it = movableVertices.erase(it);
        else
            ++it;
    }

    if (movableVertices.empty())
        return;

    smoothAndProject(iterations, &movableVertices);
}

void QuadExtractor::cleanupTriangles()
{
    if (m_remeshedVertices.empty() || m_remeshedPolygons.empty())
        return;

    using Edge = std::pair<size_t, size_t>;
    const auto edgeOf = [](size_t a, size_t b) {
        return std::make_pair(std::min(a, b), std::max(a, b));
    };
    const auto faceHasRepeatedVertex = [](const std::vector<size_t>& face) {
        std::set<size_t> vertices(face.begin(), face.end());
        return vertices.size() != face.size();
    };
    const auto canonicalFace = [](const std::vector<size_t>& face) {
        std::vector<size_t> best;
        std::vector<size_t> reversed(face.rbegin(), face.rend());
        for (const std::vector<size_t>* winding : {
                 &face, static_cast<const std::vector<size_t>*>(&reversed) }) {
            for (size_t start = 0; start < winding->size(); ++start) {
                std::vector<size_t> candidate;
                candidate.reserve(winding->size());
                for (size_t i = 0; i < winding->size(); ++i)
                    candidate.push_back((*winding)[(start + i) % winding->size()]);
                if (best.empty() || candidate < best)
                    best = std::move(candidate);
            }
        }
        return best;
    };
    const auto polygonNormal = [](const std::vector<Vector3>& positions) {
        Vector3 normal;
        for (size_t i = 1; i + 1 < positions.size(); ++i) {
            normal += Vector3::crossProduct(positions[i] - positions[0],
                positions[i + 1] - positions[0]);
        }
        return normal;
    };

    // The route of a triangle is the ladder of edges crossing the quad strip that
    // leads to the nearest sink, a border or another non quad face. Every rung of
    // the ladder collapses in the same step: the strip closes up, the sink loses
    // one side, and the valence of the vertices along the way is left untouched
    // because each pair of side edges merges together with its rung.
    // Collapsing one rung at a time instead lets the surviving vertex take part in
    // the next collapse as well, which grows a fan of slivers around a single point
    const size_t maxRouteLength = 20;
    const size_t noFace = std::numeric_limits<size_t>::max();

    std::set<Edge> rejectedEdges;
    std::unordered_set<size_t> collapsedVertices;
    size_t collapseCount = 0;
    // RetoPro: the map of the edges and the routes of all triangles are made once for every state of the mesh,
    // not once for every route that is tried: a route that is refused leaves the mesh as it is, and the next turn
    // only takes the next route of the same list. On a rough mesh most of the time of this pass went into making
    // the same map again. The route that is taken, and so the result, is the same as before.
    struct RouteCandidate {
        std::vector<Edge> rungs;
        std::set<size_t> faces;
        size_t sink;
    };
    std::map<Edge, std::vector<size_t>> edgeFaces;
    std::vector<RouteCandidate> routeCandidates;
    std::unordered_set<size_t> borderVertices;
    bool meshChanged = true;
    for (;;) {
        if (meshChanged) {
            edgeFaces.clear();
            for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
                const auto& face = m_remeshedPolygons[faceIndex];
                for (size_t i = 0; i < face.size(); ++i)
                    edgeFaces[edgeOf(face[i], face[(i + 1) % face.size()])].push_back(faceIndex);
            }
        }

        auto walkRoute = [&](size_t startFace, const Edge& startEdge,
                             std::vector<Edge>* rungs,
                             std::set<size_t>* dissolvedFaces,
                             size_t* sinkFace) {
            rungs->clear();
            dissolvedFaces->clear();
            dissolvedFaces->insert(startFace);
            *sinkFace = noFace;
            std::set<size_t> rungVertices;
            size_t currentFace = startFace;
            Edge rung = startEdge;
            for (;;) {
                if (rungs->size() >= maxRouteLength)
                    return false;
                // Two rungs sharing a vertex would collapse into each other
                if (!rungVertices.insert(rung.first).second)
                    return false;
                if (!rungVertices.insert(rung.second).second)
                    return false;
                rungs->push_back(rung);
                const auto& incident = edgeFaces[rung];
                if (1 == incident.size())
                    return true;
                if (2 != incident.size())
                    return false;
                const size_t neighbor = incident[0] == currentFace
                    ? incident[1]
                    : incident[0];
                if (dissolvedFaces->end() != dissolvedFaces->find(neighbor))
                    return false;
                const auto& neighborFace = m_remeshedPolygons[neighbor];
                if (4 != neighborFace.size()) {
                    *sinkFace = neighbor;
                    return true;
                }
                size_t entry = neighborFace.size();
                for (size_t i = 0; i < neighborFace.size(); ++i) {
                    if (edgeOf(neighborFace[i], neighborFace[(i + 1) % neighborFace.size()]) == rung) {
                        entry = i;
                        break;
                    }
                }
                if (entry >= neighborFace.size())
                    return false;
                dissolvedFaces->insert(neighbor);
                currentFace = neighbor;
                rung = edgeOf(neighborFace[(entry + 2) % 4], neighborFace[(entry + 3) % 4]);
            }
        };

        if (meshChanged) {
            routeCandidates.clear();
            for (size_t startFace = 0; startFace < m_remeshedPolygons.size(); ++startFace) {
                const auto& triangle = m_remeshedPolygons[startFace];
                if (3 != triangle.size() || faceHasRepeatedVertex(triangle))
                    continue;
                for (size_t i = 0; i < 3; ++i) {
                    const Edge startEdge = edgeOf(triangle[i], triangle[(i + 1) % 3]);
                    RouteCandidate candidate;
                    candidate.sink = noFace;
                    if (walkRoute(startFace, startEdge, &candidate.rungs, &candidate.faces, &candidate.sink))
                        routeCandidates.push_back(std::move(candidate));
                }
            }
            // The border rule of the organic core's mergedPosition(): where a vertex on the border of the mesh and
            // one inside become one, the border vertex stays where it is. In the middle it would leave the boundary:
            // the rim of a symmetry cut got dents of a quad's depth here, more than snapRim() puts back, and the
            // mirrored halves did not meet. A held curve goes first: a vertex on one is placed by heldMergePosition().
            borderVertices.clear();
            for (const auto& it : edgeFaces)
                if (1 == it.second.size()) {
                    borderVertices.insert(it.first.first);
                    borderVertices.insert(it.first.second);
                }
            meshChanged = false;
        }
        // The shorter the ladder, the less of the surrounding mesh it takes with it; of equal ones the first
        const RouteCandidate* chosen = nullptr;
        for (const RouteCandidate& candidate : routeCandidates) {
            if (rejectedEdges.end() != rejectedEdges.find(candidate.rungs.front()))
                continue;
            if (nullptr == chosen || candidate.rungs.size() < chosen->rungs.size())
                chosen = &candidate;
        }
        if (nullptr == chosen)
            break;
        const std::vector<Edge>& route = chosen->rungs;
        const std::set<size_t>& routeFaces = chosen->faces;
        const size_t routeSink = chosen->sink;

        std::unordered_map<size_t, size_t> mergedInto;
        std::unordered_map<size_t, Vector3> mergedPositions;
        std::unordered_map<size_t, size_t> heldPartner;
        bool routeAllowed = true;
        for (const auto& rung : route) {
            // A strip along an embedded loop closes up onto the loop, and one that would pinch a loop stays.
            Vector3 mergedPosition;
            if (!heldMergePosition(rung.first, rung.second, &mergedPosition)) {
                routeAllowed = false;
                break;
            }
            const bool firstOnBorder = borderVertices.end() != borderVertices.find(rung.first);
            const bool secondOnBorder = borderVertices.end() != borderVertices.find(rung.second);
            if (firstOnBorder != secondOnBorder
                && (m_heldGrid.empty() || (!heldVertex(rung.first) && !heldVertex(rung.second))))
                mergedPosition = m_remeshedVertices[firstOnBorder ? rung.first : rung.second];
            mergedInto.insert({ rung.second, rung.first });
            mergedPositions.insert({ rung.first, mergedPosition });
            if (!m_heldGrid.empty()) {
                const bool firstHeld = heldVertex(rung.first), secondHeld = heldVertex(rung.second);
                if (firstHeld != secondHeld)
                    heldPartner.insert({ firstHeld ? rung.second : rung.first, firstHeld ? rung.first : rung.second });
            }
        }
        // A point that comes to a loop brings its edges along: one of them to another point of a loop would
        // become a chord across the loop, unless the loop has that edge already.
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size() && routeAllowed && !heldPartner.empty(); ++faceIndex) {
            const auto& face = m_remeshedPolygons[faceIndex];
            for (size_t i = 0; i < face.size() && routeAllowed; ++i) {
                const auto& findPartner = heldPartner.find(face[i]);
                if (heldPartner.end() == findPartner)
                    continue;
                for (const size_t neighbor : { face[(i + 1) % face.size()], face[(i + face.size() - 1) % face.size()] }) {
                    if (neighbor == findPartner->second || !heldVertex(neighbor))
                        continue;
                    if (edgeFaces.end() == edgeFaces.find(edgeOf(findPartner->second, neighbor)))
                        routeAllowed = false;
                }
            }
        }
        if (!routeAllowed) {
            rejectedEdges.insert(route.front());
            continue;
        }
        const auto rewriteVertex = [&](size_t vertex) {
            const auto& findMerged = mergedInto.find(vertex);
            return mergedInto.end() == findMerged ? vertex : findMerged->second;
        };
        const auto rewritePosition = [&](size_t vertex) {
            const auto& findPosition = mergedPositions.find(vertex);
            return mergedPositions.end() == findPosition
                ? m_remeshedVertices[vertex]
                : findPosition->second;
        };

        std::vector<std::vector<size_t>> rewritten;
        rewritten.reserve(m_remeshedPolygons.size());
        std::set<std::vector<size_t>> touchedFaces;
        std::map<Edge, size_t> touchedEdgeCounts;
        bool valid = true;
        for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
            const auto& face = m_remeshedPolygons[faceIndex];
            std::vector<size_t> candidate;
            candidate.reserve(face.size());
            bool touched = false;
            for (const auto& vertex : face) {
                const size_t rewrittenVertex = rewriteVertex(vertex);
                if (rewrittenVertex != vertex
                    || mergedPositions.end() != mergedPositions.find(vertex))
                    touched = true;
                if (candidate.empty() || candidate.back() != rewrittenVertex)
                    candidate.push_back(rewrittenVertex);
            }
            if (candidate.size() > 1 && candidate.front() == candidate.back())
                candidate.pop_back();
            // The strip faces and a triangle sink are meant to disappear, everything
            // else has to come out of the collapse with the shape it went in with,
            // apart from the sink which gives up exactly one side
            const bool dissolving = routeFaces.end() != routeFaces.find(faceIndex)
                || (faceIndex == routeSink && 3 == face.size());
            if (dissolving) {
                if (candidate.size() >= 3) {
                    valid = false;
                    break;
                }
                continue;
            }
            const size_t expectedSize = faceIndex == routeSink ? face.size() - 1 : face.size();
            if (candidate.size() != expectedSize || faceHasRepeatedVertex(candidate)) {
                valid = false;
                break;
            }
            if (touched) {
                std::vector<Vector3> before;
                before.reserve(face.size());
                for (const auto& vertex : face)
                    before.push_back(m_remeshedVertices[vertex]);
                std::vector<Vector3> after;
                after.reserve(candidate.size());
                for (const auto& vertex : candidate)
                    after.push_back(rewritePosition(vertex));
                if (Vector3::dotProduct(polygonNormal(before), polygonNormal(after)) <= 0.0) {
                    valid = false;
                    break;
                }
                // A face that duplicates another one must share every vertex with it,
                // so both of them are among the faces touched by the collapse
                if (!touchedFaces.insert(canonicalFace(candidate)).second) {
                    valid = false;
                    break;
                }
                for (size_t i = 0; i < candidate.size(); ++i) {
                    const Edge edge = edgeOf(candidate[i], candidate[(i + 1) % candidate.size()]);
                    if (mergedPositions.end() == mergedPositions.find(edge.first)
                        && mergedPositions.end() == mergedPositions.find(edge.second))
                        continue;
                    if (++touchedEdgeCounts[edge] > 2) {
                        valid = false;
                        break;
                    }
                }
                if (!valid)
                    break;
            }
            rewritten.push_back(std::move(candidate));
        }
        if (!valid) {
            rejectedEdges.insert(route.front());
            continue;
        }

        for (const auto& it : mergedPositions) {
            m_remeshedVertices[it.first] = it.second;
            collapsedVertices.insert(it.first);
        }
        m_remeshedPolygons = std::move(rewritten);
        ++collapseCount;
        meshChanged = true;
    }

    if (0 == collapseCount)
        return;

    std::map<size_t, size_t> oldToNew;
    std::vector<Vector3> compactedVertices;
    for (const auto& face : m_remeshedPolygons) {
        for (const auto vertex : face) {
            if (oldToNew.end() != oldToNew.find(vertex))
                continue;
            oldToNew[vertex] = compactedVertices.size();
            compactedVertices.push_back(m_remeshedVertices[vertex]);
        }
    }
    for (auto& face : m_remeshedPolygons) {
        for (auto& vertex : face)
            vertex = oldToNew.at(vertex);
    }
    m_remeshedVertices = std::move(compactedVertices);
    std::unordered_set<size_t> compactedCollapsedVertices;
    for (const auto& vertex : collapsedVertices) {
        const auto& findNew = oldToNew.find(vertex);
        if (oldToNew.end() != findNew)
            compactedCollapsedVertices.insert(findNew->second);
    }

    ENGINE_LOG << "Cleanup triangle faces:" << collapseCount << std::endl;
    rebuildHalfEdges();

    // The rungs met halfway, pull the closed up strips back onto the source mesh
    smoothAroundVertices(compactedCollapsedVertices, 3, 5);
}

void QuadExtractor::splitSevenEdgeFaces()
{
    if (m_remeshedVertices.empty() || m_remeshedPolygons.empty())
        return;

    std::unordered_map<size_t, std::unordered_set<size_t>> vertexNeighbors;
    for (const auto& face : m_remeshedPolygons) {
        for (size_t i = 0; i < face.size(); ++i) {
            size_t j = (i + 1) % face.size();
            vertexNeighbors[face[i]].insert(face[j]);
            vertexNeighbors[face[j]].insert(face[i]);
        }
    }

    auto flowScoreAt = [&](size_t vertex, const Vector3& direction,
                           const std::unordered_set<size_t>& faceNeighbors) {
        double best = -1.0;
        const auto& findNeighbors = vertexNeighbors.find(vertex);
        if (vertexNeighbors.end() == findNeighbors)
            return 0.0;
        bool found = false;
        for (const auto& neighbor : findNeighbors->second) {
            if (faceNeighbors.end() != faceNeighbors.find(neighbor))
                continue;
            auto incoming = (m_remeshedVertices[vertex] - m_remeshedVertices[neighbor]).normalized();
            double score = Vector3::dotProduct(incoming, direction);
            if (score > best)
                best = score;
            found = true;
        }
        return found ? best : 0.0;
    };

    auto cornerScore = [&](const std::vector<size_t>& polygon) {
        double total = 0.0;
        for (size_t i = 0; i < polygon.size(); ++i) {
            size_t h = (i + polygon.size() - 1) % polygon.size();
            size_t j = (i + 1) % polygon.size();
            auto left = (m_remeshedVertices[polygon[h]] - m_remeshedVertices[polygon[i]]).normalized();
            auto right = (m_remeshedVertices[polygon[j]] - m_remeshedVertices[polygon[i]]).normalized();
            total += std::abs(Vector3::dotProduct(left, right));
        }
        return -total / polygon.size();
    };

    size_t splitNum = 0;
    std::vector<std::vector<size_t>> polygons;
    polygons.reserve(m_remeshedPolygons.size());
    for (const auto& face : m_remeshedPolygons) {
        if (7 != face.size()) {
            polygons.push_back(face);
            continue;
        }
        std::unordered_set<size_t> uniqueVertices(face.begin(), face.end());
        if (7 != uniqueVertices.size()) {
            polygons.push_back(face);
            continue;
        }

        int bestCorner = -1;
        double bestScore = 0.0;
        for (size_t i = 0; i < 7; ++i) {
            size_t a = face[i];
            size_t b = face[(i + 3) % 7];
            const auto& findNeighbors = vertexNeighbors.find(a);
            if (vertexNeighbors.end() != findNeighbors
                && findNeighbors->second.end() != findNeighbors->second.find(b)) {
                continue;
            }
            auto direction = (m_remeshedVertices[b] - m_remeshedVertices[a]).normalized();
            std::unordered_set<size_t> aFaceNeighbors = {
                face[(i + 6) % 7], face[(i + 1) % 7], b
            };
            std::unordered_set<size_t> bFaceNeighbors = {
                face[(i + 2) % 7], face[(i + 4) % 7], a
            };
            double score = flowScoreAt(a, direction, aFaceNeighbors)
                + flowScoreAt(b, -direction, bFaceNeighbors);
            score += cornerScore({ face[i], face[(i + 1) % 7], face[(i + 2) % 7], face[(i + 3) % 7] });
            score += cornerScore({ face[(i + 3) % 7], face[(i + 4) % 7], face[(i + 5) % 7], face[(i + 6) % 7], face[i] });
            if (-1 == bestCorner || score > bestScore) {
                bestCorner = (int)i;
                bestScore = score;
            }
        }
        if (-1 == bestCorner) {
            ENGINE_LOG << "Seven edge face kept, no diagonal available" << std::endl;
            polygons.push_back(face);
            continue;
        }

        size_t i = (size_t)bestCorner;
        polygons.push_back({ face[i], face[(i + 1) % 7], face[(i + 2) % 7], face[(i + 3) % 7] });
        polygons.push_back({ face[(i + 3) % 7], face[(i + 4) % 7], face[(i + 5) % 7], face[(i + 6) % 7], face[i] });
        ++splitNum;
        vertexNeighbors[face[i]].insert(face[(i + 3) % 7]);
        vertexNeighbors[face[(i + 3) % 7]].insert(face[i]);
    }

    if (0 == splitNum)
        return;

    ENGINE_LOG << "Split seven edge faces:" << splitNum << std::endl;
    m_remeshedPolygons = std::move(polygons);
    rebuildHalfEdges();
}

void QuadExtractor::mergeSharedFiveEdgeFaces(const ProgressHandler* progressHandler)
{
    if (m_remeshedVertices.empty() || m_remeshedPolygons.empty())
        return;

    // Every merge consumes a pair of pentagons, so half the pentagon count is a
    // real ceiling on how many rounds can succeed and makes an honest
    // denominator for the fraction reported below.
    size_t pentagonCount = 0;
    for (const auto& face : m_remeshedPolygons) {
        if (5 == face.size())
            ++pentagonCount;
    }
    const size_t mergeCeiling = std::max<size_t>(1, pentagonCount / 2);

    using Edge = std::pair<size_t, size_t>;
    const auto edgeOf = [](size_t a, size_t b) {
        return std::make_pair(std::min(a, b), std::max(a, b));
    };
    const auto faceHasRepeatedVertex = [](const std::vector<size_t>& face) {
        std::set<size_t> vertices(face.begin(), face.end());
        return vertices.size() != face.size();
    };
    const auto canonicalFace = [](const std::vector<size_t>& face) {
        std::vector<size_t> best;
        std::vector<size_t> reversed(face.rbegin(), face.rend());
        for (const std::vector<size_t>* winding : {
                 &face, static_cast<const std::vector<size_t>*>(&reversed) }) {
            for (size_t start = 0; start < winding->size(); ++start) {
                std::vector<size_t> candidate;
                candidate.reserve(winding->size());
                for (size_t i = 0; i < winding->size(); ++i)
                    candidate.push_back((*winding)[(start + i) % winding->size()]);
                if (best.empty() || candidate < best)
                    best = std::move(candidate);
            }
        }
        return best;
    };
    const auto positionOf = [&](size_t vertex, size_t movedVertex, const Vector3& movedPosition) {
        return vertex == movedVertex ? movedPosition : m_remeshedVertices[vertex];
    };
    const auto faceNormal = [&](const std::vector<size_t>& face, size_t movedVertex,
                                const Vector3& movedPosition) {
        Vector3 normal;
        const auto origin = positionOf(face[0], movedVertex, movedPosition);
        for (size_t i = 1; i + 1 < face.size(); ++i) {
            normal += Vector3::crossProduct(
                positionOf(face[i], movedVertex, movedPosition) - origin,
                positionOf(face[i + 1], movedVertex, movedPosition) - origin);
        }
        return normal;
    };

    // The merged point inherits the neighbors of both ends of the collapsed edge.
    // The pair of pentagons is worth trading for a six valence point, past that
    // the singularity left behind is a worse defect than the faces it replaces
    const size_t maxMergedValence = 6;

    std::set<Edge> rejectedEdges;
    std::unordered_set<size_t> mergedVertices;
    size_t mergeCount = 0;
    std::map<Edge, std::vector<size_t>> edgeFaces;
    std::unordered_map<size_t, std::unordered_set<size_t>> vertexNeighbors;
    bool meshChanged = true;
    for (;;) {
        if (nullptr != progressHandler && *progressHandler) {
            (*progressHandler)(std::min(0.99f, (float)mergeCount / mergeCeiling),
                "Merging shared five edge faces");
        }
        // RetoPro: made again only after a merge; an edge that is refused leaves the mesh as it is.
        if (meshChanged) {
            edgeFaces.clear();
            vertexNeighbors.clear();
            for (size_t faceIndex = 0; faceIndex < m_remeshedPolygons.size(); ++faceIndex) {
                const auto& face = m_remeshedPolygons[faceIndex];
                for (size_t i = 0; i < face.size(); ++i) {
                    const size_t j = (i + 1) % face.size();
                    edgeFaces[edgeOf(face[i], face[j])].push_back(faceIndex);
                    vertexNeighbors[face[i]].insert(face[j]);
                    vertexNeighbors[face[j]].insert(face[i]);
                }
            }
            meshChanged = false;
        }

        const auto mergedValence = [&](const Edge& edge) {
            std::unordered_set<size_t> neighbors = vertexNeighbors[edge.first];
            const auto& secondNeighbors = vertexNeighbors[edge.second];
            neighbors.insert(secondNeighbors.begin(), secondNeighbors.end());
            neighbors.erase(edge.first);
            neighbors.erase(edge.second);
            return neighbors.size();
        };

        Edge sharedEdge { 0, 0 };
        bool foundShared = false;
        for (const auto& it : edgeFaces) {
            if (2 != it.second.size())
                continue;
            if (rejectedEdges.end() != rejectedEdges.find(it.first))
                continue;
            bool bothFiveEdges = true;
            for (const auto& faceIndex : it.second) {
                const auto& face = m_remeshedPolygons[faceIndex];
                std::unordered_set<size_t> uniqueVertices(face.begin(), face.end());
                if (5 != face.size() || 5 != uniqueVertices.size()) {
                    bothFiveEdges = false;
                    break;
                }
            }
            if (!bothFiveEdges)
                continue;
            if (mergedValence(it.first) > maxMergedValence)
                continue;
            sharedEdge = it.first;
            foundShared = true;
            break;
        }
        if (!foundShared)
            break;

        const size_t keep = sharedEdge.first;
        const size_t remove = sharedEdge.second;
        const size_t unmovedVertex = m_remeshedVertices.size();
        // The merged point stays on an embedded loop that one of the two ends is on.
        Vector3 keepPosition;
        if (!heldMergePosition(keep, remove, &keepPosition)) {
            rejectedEdges.insert(sharedEdge);
            continue;
        }
        std::vector<std::vector<size_t>> rewritten;
        std::vector<bool> affected;
        rewritten.reserve(m_remeshedPolygons.size());
        affected.reserve(m_remeshedPolygons.size());
        bool valid = true;
        for (const auto& face : m_remeshedPolygons) {
            bool faceAffected = false;
            for (const auto vertex : face) {
                if (keep == vertex || remove == vertex) {
                    faceAffected = true;
                    break;
                }
            }
            std::vector<size_t> candidate;
            candidate.reserve(face.size());
            for (const auto vertex : face) {
                const size_t rewrittenVertex = vertex == remove ? keep : vertex;
                if (candidate.empty() || candidate.back() != rewrittenVertex)
                    candidate.push_back(rewrittenVertex);
            }
            if (candidate.size() > 1 && candidate.front() == candidate.back())
                candidate.pop_back();
            if (faceAffected) {
                // The two five edge faces become quads, no other face is allowed to
                // degrade, otherwise the merge is trading one defect for another
                if (candidate.size() < 3
                    || (face.size() >= 4 && candidate.size() < 4)) {
                    valid = false;
                    break;
                }
                if (faceHasRepeatedVertex(candidate)) {
                    valid = false;
                    break;
                }
                const auto oldNormal = faceNormal(face, unmovedVertex, Vector3());
                const auto newNormal = faceNormal(candidate, keep, keepPosition);
                if (Vector3::dotProduct(oldNormal, newNormal) <= 0.0) {
                    valid = false;
                    break;
                }
            }
            rewritten.push_back(std::move(candidate));
            affected.push_back(faceAffected);
        }

        if (valid) {
            std::set<std::vector<size_t>> uniqueFaces;
            for (size_t faceIndex = 0; faceIndex < rewritten.size(); ++faceIndex) {
                if (!affected[faceIndex])
                    uniqueFaces.insert(canonicalFace(rewritten[faceIndex]));
            }
            std::map<Edge, size_t> keepEdgeCounts;
            for (size_t faceIndex = 0; faceIndex < rewritten.size() && valid; ++faceIndex) {
                const auto& face = rewritten[faceIndex];
                if (affected[faceIndex]
                    && !uniqueFaces.insert(canonicalFace(face)).second) {
                    valid = false;
                    break;
                }
                for (size_t i = 0; i < face.size(); ++i) {
                    const Edge edge = edgeOf(face[i], face[(i + 1) % face.size()]);
                    if (keep != edge.first && keep != edge.second)
                        continue;
                    if (++keepEdgeCounts[edge] > 2) {
                        valid = false;
                        break;
                    }
                }
            }
        }
        if (!valid) {
            rejectedEdges.insert(sharedEdge);
            continue;
        }

        m_remeshedVertices[keep] = keepPosition;
        m_remeshedPolygons = std::move(rewritten);
        mergedVertices.insert(keep);
        ++mergeCount;
        meshChanged = true;
    }

    if (0 == mergeCount)
        return;

    std::map<size_t, size_t> oldToNew;
    std::vector<Vector3> compactedVertices;
    for (const auto& face : m_remeshedPolygons) {
        for (const auto vertex : face) {
            if (oldToNew.end() != oldToNew.find(vertex))
                continue;
            oldToNew[vertex] = compactedVertices.size();
            compactedVertices.push_back(m_remeshedVertices[vertex]);
        }
    }
    for (auto& face : m_remeshedPolygons) {
        for (auto& vertex : face)
            vertex = oldToNew.at(vertex);
    }
    m_remeshedVertices = std::move(compactedVertices);
    std::unordered_set<size_t> compactedMergedVertices;
    for (const auto& vertex : mergedVertices) {
        const auto& findNew = oldToNew.find(vertex);
        if (oldToNew.end() != findNew)
            compactedMergedVertices.insert(findNew->second);
    }

    ENGINE_LOG << "Merge shared five edge faces:" << mergeCount << std::endl;
    rebuildHalfEdges();

    // The two pentagons closed up around the merged point, pull the patch back
    // onto the source mesh
    smoothAroundVertices(compactedMergedVertices, 3, 5);
}

}

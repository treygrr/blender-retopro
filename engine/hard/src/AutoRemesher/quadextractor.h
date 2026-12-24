/*
 *  Copyright (c) 2020 Jeremy HU <jeremy-at-dust3d dot org>. All rights reserved. 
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
#ifndef AUTO_REMESHER_QUAD_EXTRACTOR_H
#define AUTO_REMESHER_QUAD_EXTRACTOR_H
#include <AutoRemesher/Guides>
#include <AutoRemesher/Progress>
#include <AutoRemesher/Vector2>
#include <AutoRemesher/Vector3>
#include <cstdint>
#include <map>
#include <set>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace AutoRemesher {

class QuadExtractor {
public:
    QuadExtractor(const std::vector<Vector3>* vertices,
        const std::vector<std::vector<size_t>>* triangles,
        const std::vector<std::vector<Vector2>>* triangleUvs)
        : m_vertices(vertices)
        , m_triangles(triangles)
        , m_triangleUvs(triangleUvs)
    {
    }

    const std::vector<Vector3>& remeshedVertices()
    {
        return m_remeshedVertices;
    }

    const std::vector<std::vector<size_t>>& remeshedQuads()
    {
        return m_remeshedPolygons;
    }

    // The raw connections produced by extractConnections(), before graph cleanup.
    const std::vector<std::pair<Vector3, Vector3>>& extractedConnections() const
    {
        return m_extractedConnections;
    }

    void setOriginalTriangleUvs(const std::vector<std::vector<Vector2>>* originalTriangleUvs)
    {
        m_originalTriangleUvs = originalTriangleUvs;
    }

    void setSingularVertices(const std::vector<size_t>* singularVertices)
    {
        m_singularVertices = singularVertices;
    }

    void setProgressHandler(ProgressHandler progressHandler)
    {
        m_progressHandler = std::move(progressHandler);
    }

    // Per connection of extractedConnections(): 0 untouched, 1 on a triangle whose uv
    // was repaired, 2 added by holdSingularLines(). Drives the [Param] preview color.
    const std::vector<uint8_t>& extractedConnectionMoved() const
    {
        return m_extractedConnectionMoved;
    }

    // Curves that output vertices only slide along: the embedded loops of this island. The clean-up passes
    // leave their edges alone.
    void setHeldCurves(const std::vector<HeldCurve>* curves)
    {
        m_heldCurves = curves;
    }

    // ENGINE_CONTRACT section 10. A boundary loop of the raw mesh is a real opening when at least half of its
    // vertices lie within one working-mesh edge of a boundary edge of the working mesh; it is kept when
    // `keepOpenings` is set. A loop with two consecutive vertices within a quarter of a working-mesh edge of the
    // cut plane (nx, ny, nz, d with n.p = d; null for none) is never filled. Every other loop of up to 65 edges
    // is filled, which is all that happens without this call.
    void setOpeningRules(bool keepOpenings, const double* cutPlane)
    {
        m_keepOpenings = keepOpenings;
        m_hasCutPlane = nullptr != cutPlane;
        for (size_t i = 0; i < 4; ++i)
            m_cutPlane[i] = nullptr != cutPlane ? cutPlane[i] : 0.0;
    }

    bool extract();

private:
    // The isoline a connection was cut from: which uv coordinate is held constant,
    // which integer value it is held at, and which triangle produced the segment.
    struct ConnectionInfo {
        size_t triangleIndex = 0;
        int coordIndex = 0;
        int integer = 0;
    };

    const std::vector<Vector3>* m_vertices = nullptr;
    const std::vector<std::vector<size_t>>* m_triangles = nullptr;
    const std::vector<std::vector<Vector2>>* m_triangleUvs = nullptr;
    std::vector<Vector3> m_remeshedVertices;
    std::vector<std::vector<size_t>> m_remeshedPolygons;
    std::vector<std::pair<Vector3, Vector3>> m_extractedConnections;
    std::vector<uint8_t> m_extractedConnectionMoved;
    const std::vector<std::vector<Vector2>>* m_originalTriangleUvs = nullptr;
    const std::vector<size_t>* m_singularVertices = nullptr;
    ProgressHandler m_progressHandler;
    const std::vector<HeldCurve>* m_heldCurves = nullptr;
    SegmentGrid m_heldGrid; // the held curves
    SegmentGrid m_boundaryGrid; // the boundary edges of the working mesh
    // The same edges for the rim rules (fillRimDents, dissolveRimVertices, snapRim), also when only the cut
    // plane is set, and with lookups that are exact up to four working edges.
    SegmentGrid m_rimGrid;
    bool m_keepOpenings = false;
    bool m_hasCutPlane = false;
    double m_cutPlane[4] = { 0.0, 0.0, 0.0, 0.0 };
    double m_workingEdge = 0.0; // average edge of the working mesh
    double m_heldTolerance = 0.0;
    std::map<std::pair<size_t, size_t>, ConnectionInfo> m_connectionInfos;
    std::set<std::pair<size_t, size_t>> m_addedConnections;
    std::set<std::pair<size_t, size_t>> m_halfEdges;
    // The cross points that lie on a corner of the working mesh's boundary: simplifyGraph() leaves them in the
    // graph (collectRimCorners).
    std::unordered_set<size_t> m_cornerNodes;
    // The faces that fixHoleWithQuads() made: removeIsolatedFaces() tells a closed hole from the faces around it.
    std::set<std::vector<size_t>> m_capFaces;

    void extractConnections(std::vector<Vector3>* crossPoints,
        std::vector<size_t>* sourceTriangles,
        std::set<std::pair<size_t, size_t>>* connections);
    void holdSingularLines(std::vector<Vector3>* crossPoints,
        std::vector<size_t>* sourceTriangles,
        std::set<std::pair<size_t, size_t>>* connections);
    void extractEdges(const std::set<std::pair<size_t, size_t>>& connections,
        std::unordered_map<size_t, std::unordered_set<size_t>>* edgeConnectMap);
    bool collapseShortEdges(std::vector<Vector3>* crossPoints,
        std::unordered_map<size_t, std::unordered_set<size_t>>* edgeConnectMap);
    bool collapseTriangles(std::vector<Vector3>* crossPoints,
        std::unordered_map<size_t, std::unordered_set<size_t>>* edgeConnectMap);
    bool removeSingleEndpoints(std::vector<Vector3>* crossPoints,
        std::unordered_map<size_t, std::unordered_set<size_t>>* edgeConnectMap);
    void collapseEdge(std::vector<Vector3>* crossPoints,
        std::unordered_map<size_t, std::unordered_set<size_t>>* edgeConnectMap,
        const std::pair<size_t, size_t>& edge);
    void extractMesh(std::vector<Vector3>& points,
        const std::vector<size_t>& pointSourceTriangles,
        std::unordered_map<size_t, std::unordered_set<size_t>>& edgeConnectMap,
        std::vector<std::vector<size_t>>* quads);
    void simplifyGraph(std::unordered_map<size_t, std::unordered_set<size_t>>& graph);
    void collectRimCorners(const std::vector<Vector3>& crossPoints);
    bool wholePart(const std::vector<std::vector<size_t>>& group, size_t largest) const;
    void searchBoundaries(const std::set<std::pair<size_t, size_t>>& halfEdges,
        std::vector<std::vector<size_t>>* loops);
    void fixHoleWithQuads(std::vector<size_t>& hole, bool checkScore = true, bool checkPlane = true);
    // The holes that fixHoles() could not close with a well-shaped quad are closed all the same (round three).
    void closeLeftHoles();
    bool testPointInTriangle(const std::vector<Vector3>& points,
        const std::vector<size_t>& triangle,
        const std::vector<size_t>& testPoints);
    bool removeIsolatedFaces();
    void smoothAndProject(size_t iterations,
        const std::unordered_set<size_t>* movableVertices = nullptr);
    void smoothAroundVertices(const std::unordered_set<size_t>& seedVertices,
        size_t rings, size_t iterations);
    void splitSixEdgeFaces();
    void switchHighValenceEdges();
    void convertTriangleAndFiveEdgeFans();
    void collapseThreeValenceDiagonals();
    void mergeDoubleSharedEdgeQuads();
    void mergeThreeAndFiveValenceTriangles();
    void collapseThreeValenceCorners();
    void splitHighValenceTriangleFans();
    void collapseThreeValenceEdgePairs();
    void cleanupTriangles();
    void splitSevenEdgeFaces();
    // Merges one edge per pass over the whole polygon set, so it reports from
    // inside its round loop instead of running silently to completion.
    void mergeSharedFiveEdgeFaces(const ProgressHandler* progressHandler = nullptr);
    bool removeNonManifoldFaces();
    void rebuildHalfEdges();
    void fixHoles();
    void prepareRules();
    bool loopOnCutPlane(const std::vector<size_t>& loop) const;
    bool loopIsRealOpening(const std::vector<size_t>& loop) const;
    // A boundary loop of the result that fixHoles() leaves open: the cut, or an opening that is kept.
    bool staysOpen(const std::vector<size_t>& loop) const
    {
        return loopOnCutPlane(loop) || (m_keepOpenings && loopIsRealOpening(loop));
    }
    bool fillRimDents(); // true when it added a face
    void dissolveRimVertices();
    void snapRim();
    // The held curve a point lies on: -1 none, -2 where two of them cross.
    int heldCurveAt(const Vector3& point, double* arc = nullptr, Vector3* closest = nullptr) const
    {
        return m_heldGrid.empty() ? -1 : m_heldGrid.curveAt(point, m_heldTolerance, arc, closest);
    }
    // The clean-up passes ask these before they change the mesh, so that an embedded loop stays an edge loop.
    // True when the vertex lies on a held curve.
    bool heldVertex(size_t vertex) const
    {
        return !m_heldGrid.empty() && -1 != heldCurveAt(m_remeshedVertices[vertex]);
    }
    // True when the edge between two vertices runs along a held curve: such an edge is not removed or turned.
    bool heldEdge(size_t first, size_t second) const;
    // Where the vertex goes that the two ends of an edge merge into; false when they must not merge, because
    // that would pinch a held curve or join two of them. Without held curves: the middle, as upstream.
    // `joined` says that the two are the ends of an edge; two points of held curves that no edge joins never merge.
    bool heldMergePosition(size_t first, size_t second, Vector3* position, bool joined = true) const;
};

}

#endif

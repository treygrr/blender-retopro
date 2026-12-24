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
#include <memory>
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

    // `curves`: the edges of the working mesh that Loop strokes were embedded in. A vertex that starts on one of
    // them is held: while the mesh is smoothed it only slides along `targets`, the strokes themselves as fine
    // polylines (or along `curves` when there are none), so the edge loop stays on the stroke.
    void setHeldCurves(const std::vector<std::pair<Vector3, Vector3>>* curves,
        const std::vector<std::pair<Vector3, Vector3>>* targets = nullptr)
    {
        m_heldCurves = curves;
        m_heldTargets = targets;
    }

    // Which boundary loops of the extracted mesh are filled (ENGINE_CONTRACT section 10). Without this call every
    // loop of up to 65 edges is filled, as upstream does.
    //   keepOpenings: a loop of which at least half the vertices lie within one working-mesh edge of a boundary
    //     edge of the working mesh is a real opening and stays open, however short it is.
    //   cutPlane (n.p = d, or null): a loop with two consecutive vertices within a quarter of a working-mesh edge
    //     of the plane is never filled. This rule wins over the other.
    // Neither rule keeps a pocket open: a loop along a boundary of the working mesh that is shorter than half of
    // that boundary is a notch which the extraction left in the rim, and it is filled like any other artefact.
    // A loop that stays open is repaired as well, so that it is one clean ring on the boundary of the working
    // mesh: fillRimDents(), dissolveRimVertices(), snapRim().
    // `workingEdgeLength` is the average edge of the working mesh.
    void setOpeningRules(bool keepOpenings, double workingEdgeLength, const double* cutPlane)
    {
        m_keepOpenings = keepOpenings;
        m_openingEdgeLength = workingEdgeLength;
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
    const std::vector<std::pair<Vector3, Vector3>>* m_heldCurves = nullptr;
    const std::vector<std::pair<Vector3, Vector3>>* m_heldTargets = nullptr;
    std::unique_ptr<SegmentSearch> m_heldSearch, m_heldTargetSearch;
    double m_heldSegmentLength = 0.0;
    bool m_keepOpenings = false;
    double m_openingEdgeLength = 0.0;
    bool m_hasCutPlane = false;
    double m_cutPlane[4] = { 0.0, 0.0, 0.0, 0.0 };
    std::unique_ptr<SegmentSearch> m_boundarySearch;
    std::vector<size_t> m_boundarySegmentLoop; // per boundary edge of the working mesh: the boundary it belongs to
    std::vector<double> m_boundaryLoopLength;
    std::vector<double> m_boundarySegmentArc; // per boundary edge: how far along its boundary its middle lies
    std::vector<std::pair<Vector3, Vector3>> m_boundarySegments; // the boundary edges themselves
    std::map<std::pair<size_t, size_t>, ConnectionInfo> m_connectionInfos;
    std::set<std::pair<size_t, size_t>> m_addedConnections;
    std::set<std::pair<size_t, size_t>> m_halfEdges;
    // The cross points that lie on a convex corner of the working mesh's boundary: simplifyGraph() leaves them in
    // the graph (collectRimCorners).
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
    bool wholePart(const std::vector<std::vector<size_t>>& group, size_t largest);
public:
    // RetoPro: static and public, so that core_driver --selftest can call it with half edges of its own. It never
    // used the object.
    static void searchBoundaries(const std::set<std::pair<size_t, size_t>>& halfEdges,
        std::vector<std::vector<size_t>>* loops);

private:
    void fixHoleWithQuads(std::vector<size_t>& hole, bool checkScore = true);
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
    bool staysOpen(const std::vector<size_t>& loop);
    bool prepareOpeningData();
    bool prepareHeldSearch();
    bool onHeldCurve(const Vector3& position, double tolerance) const;
    Vector3 mergedPosition(size_t first, size_t second, bool firstOnBorder, bool secondOnBorder);
    void fillRimDents();
    bool fillCornerDent(size_t a, size_t b, const std::vector<size_t>& dent, double deep);
    void dissolveRimVertices();
    void snapRim();
};

}

#endif

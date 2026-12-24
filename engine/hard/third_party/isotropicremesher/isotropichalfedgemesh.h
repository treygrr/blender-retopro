/*
 *  Copyright (c) 2020-2021 Jeremy HU <jeremy-at-dust3d dot org>. All rights reserved. 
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
#ifndef ISOTROPIC_HALFEDGE_MESH_H
#define ISOTROPIC_HALFEDGE_MESH_H
#include <cstdint>
#include <set>
#include <functional>
#include "vector3.h"
#include <cstdint>

class IsotropicHalfedgeMesh
{
public:
    struct Halfedge;
      
    struct Vertex
    {
        Vector3 position;
        Halfedge *firstHalfedge = nullptr;
        Vertex *previousVertex = nullptr;
        Vertex *nextVertex = nullptr;
        int initialFaces = 0;
        int _valence = -1;
        bool _isBoundary = false;
        Vector3 _normal;
        Vector3 _smoothNormal; // Smooth normal from input (propagated through splits)
        bool removed = false;
        size_t debugIndex = 0;
        size_t outputIndex = 0;
        bool featured = false;
        // RetoPro: more than one fan of faces meets in this vertex (vertices glued together in the
        // input). Walks round it see one fan only, so it is never removed by a collapse.
        bool pinched = false;
        double targetEdgeLength = 0.0; // 0 = use global default in split/collapse
        // RetoPro: the target before the sizing function, see IsotropicHalfedgeMesh::sizing
        double baseTargetEdgeLength = 0.0;
        Vertex *_allocLink = nullptr;
    };

    struct Face
    {
        Halfedge *halfedge = nullptr;
        Face *previousFace = nullptr;
        Face *nextFace = nullptr;
        Vector3 _normal;
        bool removed = false;
        size_t debugIndex = 0;
        Face *_allocLink = nullptr;
    };

    struct Halfedge
    {
        Vertex *startVertex = nullptr;
        Face *leftFace = nullptr;
        Halfedge *nextHalfedge = nullptr;
        Halfedge *previousHalfedge = nullptr;
        Halfedge *oppositeHalfedge = nullptr;
        int featureState = -1;
        size_t debugIndex = 0;
        Halfedge *_allocLink = nullptr;
    };
    
    IsotropicHalfedgeMesh(const std::vector<Vector3> &vertices,
        const std::vector<std::vector<size_t>> &faces);
    ~IsotropicHalfedgeMesh();
    
    double averageEdgeLength();
    void breakEdge(Halfedge *halfedge);
    // RetoPro: with `collapseTo` the vertex that stays, the end of the halfedge, goes there and not
    // to the middle of the edge.
    bool collapseEdge(Halfedge *halfedge, double maxEdgeLengthSquared, const Vector3 *collapseTo=nullptr);
    bool flipEdge(Halfedge *halfedge);
    void relaxVertex(Vertex *vertex);
    size_t vertexValence(Vertex *vertex, bool *isBoundary=nullptr);
    Face *moveToNextFace(Face *face);
    Vertex *moveToNextVertex(Vertex *vertex);
    void updateVertexValences();
    void updateVertexNormals();
    void updateTriangleNormals();
    void featureEdges(double radians);
    void featureBoundaries();
    // RetoPro: when set, the target edge length of a vertex is its base target times
    // this factor at its position. `normal` may be zero (unknown).
    std::function<double(const Vector3 &position, const Vector3 &normal)> sizing;
    // RetoPro: above 0, creases are kept. A crease is an edge whose two faces, as they lie now, meet
    // at this angle or more. It is not flipped, a vertex on it moves only along it, and one where
    // another number of creases than two meet stays where it is.
    double creaseRadians = 0.0;
    bool isCrease(Halfedge *halfedge);
    size_t creaseCount(Vertex *vertex);
    // RetoPro: every walk round a vertex is limited by count. A ring cannot have more halfedges than
    // the mesh has, so a walk that takes more steps goes round damaged links and would never end.
    // It then stops, sets this flag, and from there on every walk and every operation of this mesh
    // does nothing: the caller must throw the mesh away (see IsotropicRemesher::failed()).
    bool walkOverflowed() const
    {
        return m_walkOverflowed;
    }
    // RetoPro: true when every face that is left is a triangle of vertices that are left and the
    // opposite links pair up. Linear in the number of faces.
    bool isConsistent();
    void iterateVertexHalfedges(Vertex *vertex, std::function<bool(Halfedge *halfedge)> handler);
private:
    Vertex *m_firstVertex = nullptr;
    Vertex *m_lastVertex = nullptr;
    Face *m_firstFace = nullptr;
    Face *m_lastFace = nullptr;
    size_t m_debugVertexIndex = 0;
    size_t m_debugFaceIndex = 0;
    size_t m_debugHalfedgeIndex = 0;
    Vertex *m_vertexAllocLink = nullptr;
    Face *m_faceAllocLink = nullptr;
    Halfedge *m_halfedgeAllocLink = nullptr;
    
    static inline uint64_t makeHalfedgeKey(size_t first, size_t second)
    {
        return (first << 32) | second;
    }
    
    static inline uint64_t swapHalfedgeKey(uint64_t key)
    {
        return makeHalfedgeKey(key & 0xffffffff, key >> 32);
    }
    
    Face *firstFace()
    {
        return m_firstFace;
    }
    
    Vertex *firstVertex()
    {
        return m_firstVertex;
    }
    
    Face *newFace();
    Vertex *newVertex();
    Halfedge *newHalfedge();
    void linkFaceHalfedges(std::vector<Halfedge *> &halfedges);
    void updateFaceHalfedgesLeftFace(std::vector<Halfedge *> &halfedges,
        Face *leftFace);
    void linkHalfedgePair(Halfedge *first, Halfedge *second);
    void breakFace(Face *leftOldFace,
        Halfedge *halfedge,
        Vertex *breakPointVertex,
        std::vector<Halfedge *> &leftNewFaceHalfedges,
        std::vector<Halfedge *> &leftOldFaceHalfedges);
    void pointerVertexToNewVertex(Vertex *vertex, Vertex *replacement);
    bool testLengthSquaredAroundVertex(Vertex *vertex, 
        const Vector3 &target, 
        double maxEdgeLengthSquared);
    bool isVertexPairConnected(Vertex *first, Vertex *second);
    bool testMoveWouldDegenerate(Vertex *vertex, const Vector3 &target);
    bool testCollapseWouldFoldOrDegenerate(Vertex *vertex,
        Vertex *otherVertex,
        const Vector3 &collapseTo,
        Face *removedFaceOne,
        Face *removedFaceTwo);
    void collectVerticesAroundVertex(Vertex *vertex,
        std::set<Vertex *> *vertices);
    void featureHalfedge(Halfedge *halfedge, double radians);
    bool m_walkOverflowed = false;
    size_t walkLimit() const
    {
        return m_debugHalfedgeIndex + 1;
    }
    size_t walkOverflow();
};

#endif

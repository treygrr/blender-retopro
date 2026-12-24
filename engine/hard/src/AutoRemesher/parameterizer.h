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
#ifndef AUTO_REMESHER_PARAMETERIZER_H
#define AUTO_REMESHER_PARAMETERIZER_H
#include <AutoRemesher/Guides>
#include <AutoRemesher/Progress>
#include <AutoRemesher/Vector2>
#include <AutoRemesher/Vector3>
#include <map>
#include <memory>
#include <utility>
#include <vector>

namespace AutoRemesher {

class Parameterizer {
public:
    Parameterizer(const std::vector<Vector3>* vertices,
        const std::vector<std::vector<size_t>>* triangles,
        const std::vector<Vector3>* triangleFieldVectors)
        : m_vertices(vertices)
        , m_triangles(triangles)
        , m_triangleFieldVectors(triangleFieldVectors)
    {
    }

    // RetoPro: false when the cover that parameterize() made cannot be turned into a mesh: its uvs are
    // not finite, or it holds far more quads than its sizes asked for. That is what an over-constrained
    // solve gives: with a sharp angle near 0 almost every edge of the working mesh is a hard edge that
    // must lie on a grid line, the cover came back with a thousand to ten thousand times the quads (1.1
    // and 11.7 million for 1000 on a 5120-triangle blob at 1.4 and 0 degrees), and the extraction, which
    // walks every grid line of every triangle, never ended. Limits by count, not by time. Two of them:
    // - more than sixteen times the quads asked for (and 256 on top): no mesh can be made of that;
    // - more than half of the inner edges are hard edges, and the cover holds more than one and a half
    //   times the quads (and 256 on top): the hard edges are noise and the solve could not honour them.
    //   The blob at 1.6, 2 and 2.6 degrees: 77, 67 and 58% hard edges, 3.2, 2.5 and 12.9 times the quads,
    //   and a clean-up of tens of seconds; at 5 degrees 39% and 0.75 times, which is a good mesh.
    // A part with many small features is honest far above its count and keeps its sharp edges: the gear of
    // tests/stress/hard_surface.py at 8000 quads and 60 degrees has 7 to 15% hard edges and 6.7 times the
    // quads on one of its coarser working meshes.
    // - a sixteenth of the quads asked for or fewer (with 16 to spare): the cover has collapsed. A rough
    //   blob of 5120 triangles with 56% hard edges at 30 degrees: 16 quads for 2050.
    bool coverIsUsable() const
    {
        if (m_expectedQuads < 0.0 || m_coverQuads < 0.0)
            return false;
        if (m_coverQuads > 16.0 * m_expectedQuads + 256.0)
            return false;
        if (16.0 * m_coverQuads + 16.0 < m_expectedQuads)
            return false;
        if (coverOutOfScaleOnRoughSurface())
            return false;
        return !(m_hardEdgeShare > 0.5 && m_coverQuads > 1.5 * m_expectedQuads + 256.0);
    }
    // RetoPro (review round two; the organic core's change 18, engine/UPSTREAM.md, with this core's figures): on a
    // rough surface, where more than three of ten inner edges are hard edges (grain, not the edges of a part: the
    // limit of QuadParameterizer's rounding lists and of collectFeatureCurves), a cover is also judged by the quads
    // it holds against the quads asked for: above 1.6 times or below a quarter, with a slack of 64, it is out of
    // scale, and the island is solved without sharp edges. Such a cover stayed under the sixteen times of above,
    // and the extraction took minutes over it [icosphere of 20480 triangles with 1% of noise at 30 degrees, 35% hard
    // edges, 3000 quads: a first solve of 89864 faces, 121 s of processor time, not done after 60 s]. A part with
    // few hard edges is not judged this way: its cover is rounded again until it comes near (the gear).
    bool coverOutOfScaleOnRoughSurface() const
    {
        if (!(m_hardEdgeShare > 0.3) || m_expectedQuads < 0.0 || m_coverQuads < 0.0)
            return false;
        return m_coverQuads > 1.6 * m_expectedQuads + 64.0 || m_coverQuads < 0.25 * m_expectedQuads - 64.0;
    }
    // RetoPro: true when parameterize() returned false because the elimination of the cover's constraints
    // was stopped by its limit (QuadParameterizer, solveQuadCover): more hard edges than a solve can hold.
    // The caller treats it as an unusable cover.
    bool constraintsOverflowed() const
    {
        return m_constraintOverflow;
    }
    size_t eliminationCoefficients() const
    {
        return m_eliminationCoefficients;
    }
    // How often the integers of the cover were rounded; more than 1 when the first cover was too large.
    int roundings() const
    {
        return m_roundings;
    }
    double expectedQuads() const
    {
        return m_expectedQuads;
    }
    double hardEdgeShare() const
    {
        return m_hardEdgeShare;
    }
    double coverQuads() const
    {
        return m_coverQuads;
    }

    std::unique_ptr<std::vector<std::vector<Vector2>>> takeTriangleUvs()
    {
        return std::move(m_triangleUvs);
    }

    const std::vector<std::vector<Vector2>>& originalTriangleUvs() const
    {
        return m_originalTriangleUvs;
    }

    const std::vector<Vector3>& singularVertexPositions() const
    {
        return m_singularVertexPositions;
    }

    const std::vector<size_t>& singularVertexIndices() const
    {
        return m_singularVertexIndices;
    }

    void setScaling(double scaling)
    {
        m_scaling = scaling;
    }

    void setGradientAdaptivity(double adaptivity)
    {
        m_adaptivity = adaptivity;
    }

    void setSharpEdgeDegrees(double degrees)
    {
        m_sharpEdgeDegrees = degrees;
    }

    void setAnisotropy(double anisotropy)
    {
        m_anisotropy = anisotropy;
    }

    void setSingularitySimplification(bool simplify)
    {
        m_singularitySimplification = simplify;
    }

    void setMaximumSingularityPairDistance(size_t faceHops)
    {
        m_maximumSingularityPairDistance = faceHops;
    }

    void setProgressHandler(ProgressHandler progressHandler)
    {
        m_progressHandler = std::move(progressHandler);
    }

    // Strokes, embedded loops and painted sizes for this island. The object pointed to must outlive
    // parameterize(). Null (the default) gives the upstream result.
    void setGuides(const SolveGuides* guides)
    {
        m_guides = guides;
    }

    bool parameterize();

private:
    const std::vector<Vector3>* m_vertices = nullptr;
    const std::vector<std::vector<size_t>>* m_triangles = nullptr;
    const std::vector<Vector3>* m_triangleFieldVectors = nullptr;
    std::unique_ptr<std::vector<std::vector<Vector2>>> m_triangleUvs;
    std::vector<Vector3> m_singularVertexPositions;
    std::vector<size_t> m_singularVertexIndices;
    std::vector<std::vector<Vector2>> m_originalTriangleUvs;
    double m_scaling = 1.0;
    double m_expectedQuads = 0.0;
    double m_coverQuads = 0.0;
    double m_hardEdgeShare = 0.0;
    bool m_constraintOverflow = false;
    size_t m_eliminationCoefficients = 0;
    int m_roundings = 0;
    double m_adaptivity = 0.5;
    double m_sharpEdgeDegrees = 90.0;
    double m_anisotropy = 1.0;
    double m_maxAspectRatio = 2.3;
    bool m_singularitySimplification = true;
    size_t m_maximumSingularityPairDistance = 6;
    ProgressHandler m_progressHandler;
    const SolveGuides* m_guides = nullptr;

    std::vector<double> computeFaceScalingField(const std::vector<Vector3>& vertices,
        const std::vector<std::vector<size_t>>& triangles,
        const std::vector<Vector3>& vertexNormals,
        const std::vector<std::vector<size_t>>& faceAroundVertexMap) const;
};

}

#endif

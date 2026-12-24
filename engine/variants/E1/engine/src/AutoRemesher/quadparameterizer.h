/*
 *  Copyright (c) 2026 Jeremy HU <jeremy-at-dust3d dot org>. All rights reserved.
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
#ifndef AUTO_REMESHER_QUAD_PARAMETERIZER_H
#define AUTO_REMESHER_QUAD_PARAMETERIZER_H

#include <AutoRemesher/Guides>
#include <AutoRemesher/Progress>
#include <AutoRemesher/Vector2>
#include <AutoRemesher/Vector3>
#include <cstddef>
#include <vector>

namespace AutoRemesher {

class QuadParameterizer {
public:
    struct Result {
        std::vector<std::vector<Vector2>> triangleUvs;
        std::vector<Vector3> field;
        std::vector<int> cornerRotations;
        std::vector<size_t> singularVertices;
    };
    static bool parameterize(const std::vector<Vector3>& vertices,
        const std::vector<std::vector<size_t>>& triangles,
        const std::vector<Vector3>* guidance, double scaling,
        double hardEdgeDegrees, Result* result,
        const std::vector<double>* faceScaling = nullptr,
        const std::vector<double>* faceScalingU = nullptr,
        const std::vector<double>* faceScalingV = nullptr,
        // Reports 0..1 across the quad cover solve, which is the single longest
        // step of the whole pipeline and would otherwise be one silent block.
        const ProgressHandler* progressHandler = nullptr,
        // Guides (all optional). `guides`: guided faces resist the curl correction with `guideRowWeight` times
        // their magnitude, and their data terms weigh 1 + `guideCoverBoost` times their influence in the cover
        // solve. `hardEdges`: edges of embedded loops become integer lines like sharp edges. `absoluteScale`
        // above zero replaces scaling times the average edge length of this mesh.
        const FaceGuides* guides = nullptr, double guideRowWeight = 0.0, double guideCoverBoost = 0.0,
        const EdgeSet* hardEdges = nullptr, double absoluteScale = 0.0);
};

}
#endif

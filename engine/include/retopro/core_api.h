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
#pragma once
#include <AutoRemesher/Vector3>
#include <cstddef>
#include <functional>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

namespace retopro {

using Vec3 = AutoRemesher::Vector3;
using Faces = std::vector<std::vector<size_t>>;

enum class StrokeKind { Flow = 0, Loop = 1, Density = 2 };

struct CoreStroke {
    StrokeKind kind = StrokeKind::Flow;
    bool closed = false;
    double strength = 1.0;        // 0..1, per stroke
    double radius = 0.0;          // > 0, in the units of the mesh
    double sizeMultiplier = 1.0;  // Density only
    std::vector<Vec3> points;     // closed strokes do not repeat the first point
    std::vector<Vec3> normals;    // same size as points; zero vector = unknown
};

struct WorkingParams {            // changing any of these needs a new working mesh
    size_t targetTriangles = 0;   // must be > 0
    double adaptivity = 0.5;
    double sharpDegrees = 90.0;
    double smoothNormalDegrees = 0.0;
};

struct SolveParams {              // cheap to change between solves
    double scaling = 1.0;         // quad edge relative to the working edge; faces ~ 1 / scaling^2
    double anisotropy = 0.0;
    double guideStrength = 0.8;   // 0..1; 0 disables Flow and Loop
    bool keepOpenings = true;
    bool hasCutPlane = false;     // loops on this plane are never filled; "on" is defined in contract section 10
    double cutPlane[4] = { 0, 0, 0, 0 };  // nx, ny, nz, d: n.p = d
};

struct IslandInfo {
    size_t inputTriangles = 0, workingTriangles = 0, outputFaces = 0;
    double inputArea = 0.0;
    bool failed = false;
    std::string message;
    // The island has a mesh, but the core gave up its sharp edges to get one: the quad cover with them was
    // unusable or out of scale. A caller should prefer a solve without this flag.
    bool sharpEdgesDropped = false;
};

struct SolveResult {
    std::vector<Vec3> vertices;
    Faces faces;                  // 3 or more corners
    std::vector<IslandInfo> islands;
};

struct CoreError : std::runtime_error { using std::runtime_error::runtime_error; };

typedef std::function<void(double fraction, const char* message)> ProgressFn;  // 0..1 per call, serialised

enum Capability : unsigned { CapFlow = 1, CapLoop = 2, CapDensity = 4, CapKeepOpenings = 8, CapCutPlane = 16 };

class CoreSession {
public:
    CoreSession(std::vector<Vec3> vertices, Faces triangles, std::vector<CoreStroke> strokes);
    ~CoreSession();
    CoreSession(const CoreSession&) = delete;
    CoreSession& operator=(const CoreSession&) = delete;
    void setProgress(ProgressFn progress);
    void buildWorkingMesh(const WorkingParams& params);           // may be called again
    void solve(const SolveParams& params, SolveResult* result);   // repeatable; same input, same output
    double workingEdgeLength() const;
    size_t workingTriangleCount() const;
    void workingMesh(std::vector<Vec3>* vertices, Faces* triangles) const;
    static unsigned capabilities();
    static void setThreadCount(size_t threads);   // 0 = all cores; call once, before the first session
private:
    struct Impl;
    std::unique_ptr<Impl> m_impl;
};

// Checks of single functions of the core on inputs that no mesh is known to produce; for `core_driver --selftest`.
// Returns the names of the checks that failed, each followed by a line feed. A check that does not end is a
// failure, too: the caller sets the time limit.
std::string selfTest();

}

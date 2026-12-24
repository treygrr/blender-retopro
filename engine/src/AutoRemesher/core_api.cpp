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
#include <AutoRemesher/AutoRemesher>
#include <AutoRemesher/Guides>
#include <AutoRemesher/QuadExtractor>
#include <retopro/core_api.h>
#include <algorithm>
#include <cmath>
#include <oneapi/tbb/global_control.h>
#include <set>
#include <string>
#include <utility>
#include <vector>

// CoreSession over the forked core. buildWorkingMesh() runs the first half of what upstream's remesh() did (islands,
// decimation, isotropic remeshing) and everything about the strokes that depends only on the working mesh; solve()
// runs the second half (parameterization, quad extraction) and can be called any number of times. The same calls
// give the same bytes, whatever was solved before and however many threads run.

namespace retopro {

namespace {

    bool finite(const Vec3& v)
    {
        return std::isfinite(v.x()) && std::isfinite(v.y()) && std::isfinite(v.z());
    }

    std::string strokeName(size_t index)
    {
        return "stroke " + std::to_string(index);
    }

    // The preconditions of core_api.h. The wrapper checks its files before it gets here, so a failure is a bug in
    // the caller, and saying which one is worth more than going on with numbers that mean nothing.
    AutoRemesher::GuideStroke convertStroke(const CoreStroke& in, size_t index)
    {
        if (StrokeKind::Flow != in.kind && StrokeKind::Loop != in.kind && StrokeKind::Density != in.kind)
            throw CoreError(strokeName(index) + ": unknown kind");
        if (!std::isfinite(in.strength) || !std::isfinite(in.radius) || !std::isfinite(in.sizeMultiplier))
            throw CoreError(strokeName(index) + ": strength, radius or size multiplier is not a number");
        if (in.radius < 0.0)
            throw CoreError(strokeName(index) + ": the radius is negative");
        if (!in.normals.empty() && in.normals.size() != in.points.size())
            throw CoreError(strokeName(index) + ": the number of normals differs from the number of points");
        for (const Vec3& point : in.points)
            if (!finite(point))
                throw CoreError(strokeName(index) + ": a point is not a number");
        for (const Vec3& normal : in.normals)
            if (!finite(normal))
                throw CoreError(strokeName(index) + ": a normal is not a number");
        AutoRemesher::GuideStroke out;
        out.kind = StrokeKind::Flow == in.kind ? AutoRemesher::GuideStroke::Flow
            : StrokeKind::Loop == in.kind ? AutoRemesher::GuideStroke::Loop
                                          : AutoRemesher::GuideStroke::Density;
        if (StrokeKind::Density == in.kind) {
            if (!(in.radius > 0.0))
                throw CoreError(strokeName(index) + ": a density stroke needs a radius");
            if (!(in.sizeMultiplier > 0.0))
                throw CoreError(strokeName(index) + ": the size multiplier must be greater than zero");
        }
        out.closed = in.closed;
        out.strength = std::max(0.0, std::min(1.0, in.strength));
        out.radius = in.radius;
        out.sizeMultiplier = in.sizeMultiplier;
        out.points = in.points;
        out.normals = in.normals;
        return out;
    }

}

struct CoreSession::Impl {
    std::unique_ptr<AutoRemesher::AutoRemesher> remesher;
    ProgressFn progress;
    bool hasWorkingMesh = false;

    // The core calls this from its worker threads, one call at a time (it holds a mutex), and from the calling
    // thread between the parallel parts. Each buildWorkingMesh() and each solve() counts from 0 to 1.
    static void onProgress(void* tag, float fraction, const char* status)
    {
        const ProgressFn& progress = static_cast<Impl*>(tag)->progress;
        if (progress)
            progress(fraction < 0.0f ? 0.0 : fraction > 1.0f ? 1.0 : (double)fraction, nullptr == status ? "" : status);
    }
};

CoreSession::CoreSession(std::vector<Vec3> vertices, Faces triangles, std::vector<CoreStroke> strokes)
    : m_impl(new Impl)
{
    for (const Vec3& vertex : vertices)
        if (!finite(vertex))
            throw CoreError("a vertex of the mesh is not a number");
    for (const auto& triangle : triangles) {
        if (3 != triangle.size())
            throw CoreError("the mesh has a face that is not a triangle");
        for (const size_t index : triangle)
            if (index >= vertices.size())
                throw CoreError("a triangle of the mesh refers to a vertex that does not exist");
    }
    std::vector<AutoRemesher::GuideStroke> guides;
    guides.reserve(strokes.size());
    for (size_t i = 0; i < strokes.size(); ++i)
        guides.push_back(convertStroke(strokes[i], i));
    m_impl->remesher.reset(new AutoRemesher::AutoRemesher(vertices, triangles));
    m_impl->remesher->setGuides(guides);
    m_impl->remesher->setTag(m_impl.get());
    m_impl->remesher->setProgressHandler(&Impl::onProgress);
}

CoreSession::~CoreSession() = default;

void CoreSession::setProgress(ProgressFn progress)
{
    m_impl->progress = std::move(progress);
}

void CoreSession::buildWorkingMesh(const WorkingParams& params)
{
    if (0 == params.targetTriangles)
        throw CoreError("target triangle count must be greater than zero");
    if (!std::isfinite(params.adaptivity) || !std::isfinite(params.sharpDegrees) || !std::isfinite(params.smoothNormalDegrees))
        throw CoreError("a parameter of the working mesh is not a number");
    AutoRemesher::AutoRemesher& remesher = *m_impl->remesher;
    m_impl->hasWorkingMesh = false;
    remesher.setTargetTriangleCount(params.targetTriangles);
    remesher.setGradientAdaptivity(params.adaptivity);
    remesher.setSharpEdgeDegrees(params.sharpDegrees);
    remesher.setSmoothNormalDegrees(params.smoothNormalDegrees);
    if (!remesher.buildWorkingMesh())
        throw CoreError(remesher.errorMessage().empty() ? std::string("the working mesh could not be built") : remesher.errorMessage());
    m_impl->hasWorkingMesh = true;
}

void CoreSession::solve(const SolveParams& params, SolveResult* result)
{
    if (!m_impl->hasWorkingMesh)
        throw CoreError("solve() needs a call of buildWorkingMesh() first");
    if (nullptr == result)
        throw CoreError("solve() needs a place for its result");
    if (!(params.scaling > 0.0) || !std::isfinite(params.scaling))
        throw CoreError("scaling must be greater than zero");
    if (!std::isfinite(params.anisotropy) || !std::isfinite(params.guideStrength))
        throw CoreError("a parameter of the solve is not a number");
    if (params.hasCutPlane) {
        double lengthSquared = 0.0;
        for (size_t i = 0; i < 4; ++i) {
            if (!std::isfinite(params.cutPlane[i]))
                throw CoreError("the cut plane is not a number");
            if (i < 3)
                lengthSquared += params.cutPlane[i] * params.cutPlane[i];
        }
        if (!(lengthSquared > 0.0))
            throw CoreError("the cut plane has no normal");
    }
    AutoRemesher::AutoRemesher& remesher = *m_impl->remesher;
    remesher.setScaling(params.scaling);
    remesher.setAnisotropy(params.anisotropy);
    remesher.setGuideStrength(std::max(0.0, std::min(1.0, params.guideStrength)));
    remesher.setKeepOpenings(params.keepOpenings);
    remesher.setCutPlane(params.hasCutPlane ? params.cutPlane : nullptr);
    if (!remesher.solve())
        throw CoreError(remesher.errorMessage().empty() ? std::string("the solve failed") : remesher.errorMessage());
    result->vertices = remesher.remeshedVertices();
    result->faces = remesher.remeshedQuads();
    result->islands.clear();
    result->islands.reserve(remesher.islandReports().size());
    for (const auto& report : remesher.islandReports()) {
        IslandInfo info;
        info.inputTriangles = report.inputTriangles;
        info.workingTriangles = report.workingTriangles;
        info.outputFaces = report.outputFaces;
        info.inputArea = report.inputArea;
        info.failed = report.failed;
        info.message = report.message;
        info.sharpEdgesDropped = report.sharpEdgesDropped;
        result->islands.push_back(std::move(info));
    }
}

double CoreSession::workingEdgeLength() const
{
    return m_impl->hasWorkingMesh ? m_impl->remesher->workingEdgeLength() : 0.0;
}

size_t CoreSession::workingTriangleCount() const
{
    return m_impl->hasWorkingMesh ? m_impl->remesher->isotropicTriangles().size() : 0;
}

void CoreSession::workingMesh(std::vector<Vec3>* vertices, Faces* triangles) const
{
    if (!m_impl->hasWorkingMesh) {
        vertices->clear();
        triangles->clear();
        return;
    }
    *vertices = m_impl->remesher->isotropicVertices();
    *triangles = m_impl->remesher->isotropicTriangles();
}

unsigned CoreSession::capabilities()
{
    return CapFlow | CapLoop | CapDensity | CapKeepOpenings | CapCutPlane;
}

void CoreSession::setThreadCount(size_t threads)
{
    // A plain pointer, so that the limit also holds while static objects are destroyed at exit.
    static tbb::global_control* limit = nullptr;
    delete limit;
    limit = 0 == threads ? nullptr : new tbb::global_control(tbb::global_control::max_allowed_parallelism, threads);
}

std::string selfTest()
{
    std::string failed;
    {
        // Boundary edges as a tail that runs into a ring. Wherever the walk starts, it must end; the ring is a loop
        // only when the walk starts on it.
        const std::set<std::pair<size_t, size_t>> halfEdges = { { 4, 1 }, { 1, 2 }, { 2, 3 }, { 3, 1 } };
        std::vector<std::vector<size_t>> loops;
        AutoRemesher::QuadExtractor::searchBoundaries(halfEdges, &loops);
        if (loops.size() > 1 || (1 == loops.size() && 3 != loops[0].size()))
            failed += "boundary_walk\n";
        // A plain ring is one loop.
        const std::set<std::pair<size_t, size_t>> ring = { { 1, 2 }, { 2, 3 }, { 3, 1 } };
        loops.clear();
        AutoRemesher::QuadExtractor::searchBoundaries(ring, &loops);
        if (1 != loops.size() || 3 != loops[0].size())
            failed += "boundary_ring\n";
    }
    return failed;
}

}

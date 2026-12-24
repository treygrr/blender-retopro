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
#include <retopro/core_api.h>
#include <oneapi/tbb/global_control.h>
#include <algorithm>
#include <cmath>

// CoreSession over the split core: buildWorkingMesh() runs the isotropic phase once and keeps one working mesh per
// island; solve() runs the frame field, the quad cover and the extraction on them and may be called any number of
// times. The same session with the same parameters gives the same bytes on every call.
//
// The strokes belong to the session. Density strokes and small closed Loop strokes shape the working mesh; Flow
// and Loop strokes are projected on it once, when it is built. A solve only says how strongly they count.

namespace retopro {

struct CoreSession::Impl {
    std::unique_ptr<AutoRemesher::AutoRemesher> remesher;
    ProgressFn progress;
    bool built = false;
    bool solving = false;
    double workingEdge = 0.0;

    // The core reports one 0..1 run over both phases; the interface wants 0..1 per call.
    static void onProgress(void* tag, float fraction, const char* status)
    {
        const Impl* impl = static_cast<Impl*>(tag);
        if (!impl->progress)
            return;
        const double share = AutoRemesher::AutoRemesher::workingMeshProgressShare();
        double value = impl->solving ? ((double)fraction - share) / (1.0 - share) : (double)fraction / share;
        value = value < 0.0 ? 0.0 : value > 1.0 ? 1.0 : value;
        impl->progress(value, nullptr == status ? "" : status);
    }
};

CoreSession::CoreSession(std::vector<Vec3> vertices, Faces triangles, std::vector<CoreStroke> strokes)
    : m_impl(new Impl)
{
    m_impl->remesher.reset(new AutoRemesher::AutoRemesher(vertices, triangles));
    m_impl->remesher->setTag(m_impl.get());
    m_impl->remesher->setProgressHandler(&Impl::onProgress);
    // The box of the mesh, for the limits on stroke data below.
    double low[3] = { 0.0, 0.0, 0.0 }, high[3] = { 0.0, 0.0, 0.0 };
    bool anyVertex = false;
    for (const Vec3& vertex : vertices) {
        const double at[3] = { vertex.x(), vertex.y(), vertex.z() };
        if (!(std::isfinite(at[0]) && std::isfinite(at[1]) && std::isfinite(at[2])))
            continue;
        for (size_t axis = 0; axis < 3; ++axis) {
            low[axis] = anyVertex ? std::min(low[axis], at[axis]) : at[axis];
            high[axis] = anyVertex ? std::max(high[axis], at[axis]) : at[axis];
        }
        anyVertex = true;
    }
    const double side = std::max(high[0] - low[0], std::max(high[1] - low[1], high[2] - low[2]));
    // A stroke is drawn on the surface. One with a point further from the box of the mesh than kFarSides of its
    // longest side is no drawing, and is refused: the stages behind this one walk along a stroke in steps of a
    // working edge and look for the surface within its radius, and a stroke from x = 3e38 to -3e38 with a radius of
    // 3e38 "lay on the surface" for them, with more steps than there is memory (a crash, or no end with points at
    // 1e6). A radius beyond kRadiusSides sides is cut to that: beyond the mesh it makes no difference (the wrapper
    // cuts at the same size, 1000 for a mesh that spans -1..1, so nothing changes for its strokes).
    const double kFarSides = 16.0, kRadiusSides = 500.0;
    const bool sized = anyVertex && side > 0.0 && std::isfinite(side);
    std::vector<AutoRemesher::GuideStroke> guides;
    guides.reserve(strokes.size());
    for (CoreStroke& stroke : strokes) {
        // A stroke that can do nothing is dropped here, so that the core need not look at it again.
        if (stroke.points.empty() || !(stroke.radius > 0.0) || !(stroke.strength > 0.0))
            continue;
        if (StrokeKind::Density != stroke.kind && stroke.points.size() < 2)
            continue;
        if (StrokeKind::Density == stroke.kind && !(stroke.sizeMultiplier > 0.0))
            continue;
        // Not a number, or infinite: refused (NaN fails the comparisons above; infinity does not).
        if (!sized || !std::isfinite(stroke.radius) || !std::isfinite(stroke.strength) || !std::isfinite(stroke.sizeMultiplier))
            continue;
        bool finite = true;
        for (const Vec3& point : stroke.points) {
            const double at[3] = { point.x(), point.y(), point.z() };
            for (size_t axis = 0; axis < 3 && finite; ++axis)
                finite = std::isfinite(at[axis]) && at[axis] >= low[axis] - kFarSides * side && at[axis] <= high[axis] + kFarSides * side;
            if (!finite)
                break;
        }
        if (!finite)
            continue;
        stroke.radius = std::min(stroke.radius, kRadiusSides * side);
        AutoRemesher::GuideStroke guide;
        guide.kind = StrokeKind::Loop == stroke.kind ? AutoRemesher::GuideStroke::Loop
            : StrokeKind::Density == stroke.kind ? AutoRemesher::GuideStroke::Density
                                                 : AutoRemesher::GuideStroke::Flow;
        guide.closed = stroke.closed && stroke.points.size() >= 3;
        guide.strength = stroke.strength > 1.0 ? 1.0 : stroke.strength;
        guide.radius = stroke.radius;
        guide.sizeMultiplier = stroke.sizeMultiplier;
        guide.points = std::move(stroke.points);
        if (stroke.normals.size() == guide.points.size()) {
            for (Vec3& normal : stroke.normals)
                if (!(std::isfinite(normal.x()) && std::isfinite(normal.y()) && std::isfinite(normal.z())))
                    normal = Vec3();
            guide.normals = std::move(stroke.normals);
        }
        guides.push_back(std::move(guide));
    }
    m_impl->remesher->setGuides(guides);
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
    AutoRemesher::AutoRemesher& remesher = *m_impl->remesher;
    m_impl->built = false;
    m_impl->solving = false;
    m_impl->workingEdge = 0.0;
    remesher.setTargetTriangleCount(params.targetTriangles);
    remesher.setGradientAdaptivity(params.adaptivity);
    remesher.setSharpEdgeDegrees(params.sharpDegrees);
    remesher.setSmoothNormalDegrees(params.smoothNormalDegrees);
    if (!remesher.buildWorkingMesh())
        throw CoreError("the mesh has no vertices or no triangles");
    m_impl->workingEdge = remesher.workingEdgeLength();
    m_impl->built = true;
    if (m_impl->progress)
        m_impl->progress(1.0, "");
}

void CoreSession::solve(const SolveParams& params, SolveResult* result)
{
    if (!m_impl->built)
        throw CoreError("solve() needs a call of buildWorkingMesh() first");
    if (nullptr == result)
        throw CoreError("solve() needs a result");
    if (!(params.scaling > 0.0))
        throw CoreError("scaling must be greater than zero");
    AutoRemesher::AutoRemesher& remesher = *m_impl->remesher;
    if (params.hasCutPlane) {
        const double length = std::sqrt(params.cutPlane[0] * params.cutPlane[0] + params.cutPlane[1] * params.cutPlane[1] + params.cutPlane[2] * params.cutPlane[2]);
        if (!(length > 0.0) || !std::isfinite(length) || !std::isfinite(params.cutPlane[3]))
            throw CoreError("the cut plane needs a normal");
    }
    remesher.setScaling(params.scaling);
    remesher.setAnisotropy(params.anisotropy);
    remesher.setGuideStrength(std::isfinite(params.guideStrength) ? params.guideStrength : 0.0);
    remesher.setKeepOpenings(params.keepOpenings);
    remesher.setCutPlane(params.hasCutPlane ? params.cutPlane : nullptr);
    m_impl->solving = true;
    const bool solved = remesher.solve();
    m_impl->solving = false;
    if (!solved)
        throw CoreError("the working mesh is empty");
    result->vertices = remesher.remeshedVertices();
    result->faces = remesher.remeshedQuads();
    result->islands.clear();
    for (const auto& island : remesher.islands()) {
        IslandInfo info;
        info.inputTriangles = island.inputTriangles;
        info.workingTriangles = island.triangles.size();
        info.outputFaces = island.outputFaces;
        info.inputArea = island.inputArea;
        info.failed = island.failed;
        info.message = island.message;
        info.sharpEdgesDropped = island.sharpEdgesDropped;
        result->islands.push_back(info);
    }
}

double CoreSession::workingEdgeLength() const
{
    return m_impl->workingEdge;
}

size_t CoreSession::workingTriangleCount() const
{
    return m_impl->built ? m_impl->remesher->isotropicTriangles().size() : 0;
}

void CoreSession::workingMesh(std::vector<Vec3>* vertices, Faces* triangles) const
{
    if (!m_impl->built) {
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

}

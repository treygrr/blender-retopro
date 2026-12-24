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
#include <AutoRemesher/AutoRemesher>
#include <AutoRemesher/EngineLog>
#include <AutoRemesher/IsotropicRemesher>
#include <AutoRemesher/MeshSeparator>
#include <AutoRemesher/Parameterizer>
#include <AutoRemesher/QuadExtractor>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdlib>
#include <exception>
#include <iostream>
#include <limits>
#include <memory>
#include <mutex>
#include <queue>
#include <sstream>
#include <stdexcept>
#include <string>
// Qt defines `emit` as a macro, which collides with TBB profiling.h's `void emit()`.
// macOS `<mach/mach.h>` also defines `emit`. Undefine before including TBB headers.
#if defined(__APPLE__) || defined(emit)
#undef emit
#endif

// oneAPI TBB (2021+) moved headers under <oneapi/tbb/>. Use __has_include where
// available (clang + GCC) to pick the right path, falling back to the legacy path.
#if defined(__has_include)
#if __has_include(<oneapi/tbb/blocked_range.h>)
#include <oneapi/tbb/blocked_range.h>
#else
#include <tbb/blocked_range.h>
#endif
#if __has_include(<oneapi/tbb/mutex.h>)
#include <oneapi/tbb/mutex.h>
#else
#include <tbb/mutex.h>
#endif
#if __has_include(<oneapi/tbb/parallel_for.h>)
#include <oneapi/tbb/parallel_for.h>
#include <oneapi/tbb/parallel_sort.h>
#else
#include <tbb/parallel_for.h>
#include <tbb/parallel_sort.h>
#endif
#else
#include <tbb/blocked_range.h>
#include <tbb/mutex.h>
#include <tbb/parallel_for.h>
#include <tbb/parallel_sort.h>
#endif
#include <cfloat>
#include <meshoptimizer.h>
#include <unordered_map>
#include <unordered_set>

namespace AutoRemesher {

namespace {
    const float parallelPhaseBegin = 0.03f;
    const float parallelPhaseEnd = 0.95f;

    // How an island's own 0..1 progress splits across its three stages, from the
    // measured cost of each on a typical model.  The phase report prints the
    // real accumulated times, so these can be re-checked against a run.
    const float islandResampleEnd = 0.17f;
    const float islandParameterizeEnd = 0.50f;
    // Quad extraction runs from islandParameterizeEnd to 1.0.

    const double decimateTriggerRatio = 8.0;
    const double decimateTargetRatio = 4.0;

    void markSharpEdgeVertices(const std::vector<Vector3>& vertices,
        const std::vector<unsigned int>& indices,
        double sharpEdgeRadians,
        std::vector<unsigned char>& vertexLock)
    {
        const size_t faceCount = indices.size() / 3;

        std::vector<Vector3> faceNormals(faceCount);
        tbb::parallel_for(tbb::blocked_range<size_t>(0, faceCount),
            [&](const tbb::blocked_range<size_t>& range) {
                for (size_t i = range.begin(); i != range.end(); ++i) {
                    faceNormals[i] = Vector3::normal(vertices[indices[i * 3 + 0]],
                        vertices[indices[i * 3 + 1]],
                        vertices[indices[i * 3 + 2]]);
                }
            });

        std::vector<std::pair<uint64_t, unsigned int>> edges(faceCount * 3);
        tbb::parallel_for(tbb::blocked_range<size_t>(0, faceCount),
            [&](const tbb::blocked_range<size_t>& range) {
                for (size_t i = range.begin(); i != range.end(); ++i) {
                    for (size_t j = 0; j < 3; ++j) {
                        unsigned int first = indices[i * 3 + j];
                        unsigned int second = indices[i * 3 + (j + 1) % 3];
                        if (first > second)
                            std::swap(first, second);
                        edges[i * 3 + j] = { ((uint64_t)first << 32) | second, (unsigned int)i };
                    }
                }
            });
        // Every (edge, face) pair is distinct, so the parallel sort produces the
        // same order the serial one did.
        tbb::parallel_sort(edges.begin(), edges.end());

        for (size_t i = 0; i + 1 < edges.size(); ++i) {
            if (edges[i].first != edges[i + 1].first)
                continue;
            if (Vector3::angle(faceNormals[edges[i].second],
                    faceNormals[edges[i + 1].second])
                < sharpEdgeRadians)
                continue;
            vertexLock[(size_t)(edges[i].first >> 32)] |= meshopt_SimplifyVertex_Priority;
            vertexLock[(size_t)(edges[i].first & 0xffffffffu)] |= meshopt_SimplifyVertex_Priority;
        }
    }
}

namespace {

    typedef std::function<double(const Vector3&, const Vector3&)> SizingFunction;

    // What painted sizes do to the number of faces: the area and the area-weighted mean of exp(-2 * log size).
    // A triangle longer than the spacing is sampled at the centres of its parts, so that a coarse input mesh
    // does not miss a painted area.
    void accumulatePaintedDensity(const std::vector<Vector3>& vertices,
        const std::vector<std::vector<size_t>>& triangles,
        const DensityField& density, double spacing, double* areaSum, double* weightedSum)
    {
        for (const auto& triangle : triangles) {
            const Vector3& a = vertices[triangle[0]];
            const Vector3& b = vertices[triangle[1]];
            const Vector3& c = vertices[triangle[2]];
            const double area = Vector3::area(a, b, c);
            if (!(area > 0.0))
                continue;
            const Vector3 normal = Vector3::normal(a, b, c);
            const double longest = std::sqrt(std::max((b - a).lengthSquared(),
                std::max((c - b).lengthSquared(), (a - c).lengthSquared())));
            const size_t parts = spacing > 0.0 ? std::max<size_t>(1, std::min<size_t>(12, (size_t)std::ceil(longest / spacing))) : 1;
            double sum = 0.0;
            size_t count = 0;
            const auto sample = [&](double u, double v) {
                sum += std::exp(-2.0 * density.logSize(a + (b - a) * u + (c - a) * v, normal));
                ++count;
            };
            for (size_t i = 0; i < parts; ++i)
                for (size_t j = 0; i + j < parts; ++j) {
                    sample(((double)i + 1.0 / 3.0) / (double)parts, ((double)j + 1.0 / 3.0) / (double)parts);
                    if (i + j + 1 < parts)
                        sample(((double)i + 2.0 / 3.0) / (double)parts, ((double)j + 2.0 / 3.0) / (double)parts);
                }
            *areaSum += area;
            *weightedSum += area * sum / (double)count;
        }
    }

    std::vector<Vector3> areaWeightedVertexNormals(const std::vector<Vector3>& vertices,
        const std::vector<std::vector<size_t>>& triangles)
    {
        std::vector<Vector3> normals(vertices.size());
        for (const auto& triangle : triangles) {
            const Vector3 weighted = Vector3::crossProduct(vertices[triangle[1]] - vertices[triangle[0]],
                vertices[triangle[2]] - vertices[triangle[0]]);
            for (size_t k = 0; k < 3; ++k)
                normals[triangle[k]] += weighted;
        }
        for (auto& normal : normals)
            normal.normalize();
        return normals;
    }

}

const double AutoRemesher::m_defaultSharpEdgeDegrees = 90;

double AutoRemesher::calculateAverageEdgeLength(const std::vector<Vector3>& vertices,
    const std::vector<std::vector<size_t>>& faces)
{
    double sumOfLength = 0.0;
    size_t edgeCount = 0;
    for (const auto& face : faces) {
        for (size_t i = 0; i < face.size(); ++i) {
            size_t j = (i + 1) % face.size();
            sumOfLength += (vertices[face[i]] - vertices[face[j]]).length();
            ++edgeCount;
        }
    }
    if (0 == edgeCount)
        return 0.0;
    return sumOfLength / edgeCount;
}

void AutoRemesher::initializeVoxelSize()
{
    double area = calculateMeshArea(m_vertices, m_triangles);
    double triangleArea = area / m_targetTriangleCount;
    m_voxelSize = std::sqrt(triangleArea / (0.86602540378 * 0.5));
#if AUTO_REMESHER_DEBUG
    std::cerr << "Area: " << area << " voxelSize: " << m_voxelSize << std::endl;
#endif
}

double AutoRemesher::calculateMeshArea(const std::vector<Vector3>& vertices,
    const std::vector<std::vector<size_t>>& triangles)
{
    double area = 0.0;
    for (const auto& it : triangles) {
        area += Vector3::area(vertices[it[0]], vertices[it[1]], vertices[it[2]]);
    }
    return area;
}

bool AutoRemesher::decimateIfTooDense(std::vector<Vector3>& vertices,
    std::vector<std::vector<size_t>>& triangles,
    double voxelSize,
    double sharpEdgeDegrees,
    size_t islandIndex,
    DecimationStats* stats)
{
    if (nullptr != stats)
        ++stats->islandsConsidered;

    if (vertices.empty() || triangles.empty() || voxelSize <= 0.0)
        return false;

    if (vertices.size() > (size_t)std::numeric_limits<unsigned int>::max())
        return false;

    const double targetTriangleArea = voxelSize * voxelSize * 0.86602540378 * 0.5;
    if (targetTriangleArea <= 0.0)
        return false;
    const double islandTargetTriangleCount = calculateMeshArea(vertices, triangles) / targetTriangleArea;
    if (islandTargetTriangleCount < 1.0)
        return false;

    if ((double)triangles.size() < islandTargetTriangleCount * decimateTriggerRatio)
        return false;

    const size_t decimateTriangleCount = (size_t)(islandTargetTriangleCount * decimateTargetRatio);

    std::vector<unsigned int> indices;
    indices.reserve(triangles.size() * 3);
    for (const auto& triangle : triangles) {
        if (3 != triangle.size())
            return false;
        for (size_t i = 0; i < 3; ++i)
            indices.push_back((unsigned int)triangle[i]);
    }

    Vector3 lowerBound = vertices.front();
    Vector3 upperBound = vertices.front();
    for (const auto& position : vertices) {
        for (size_t i = 0; i < 3; ++i) {
            lowerBound[i] = std::min(lowerBound[i], position[i]);
            upperBound[i] = std::max(upperBound[i], position[i]);
        }
    }
    const Vector3 center = (lowerBound + upperBound) * 0.5;

    std::vector<float> positions;
    positions.reserve(vertices.size() * 3);
    for (const auto& position : vertices) {
        positions.push_back((float)(position.x() - center.x()));
        positions.push_back((float)(position.y() - center.y()));
        positions.push_back((float)(position.z() - center.z()));
    }

    std::vector<unsigned int> remap(vertices.size());
    const size_t weldedVertexCount = meshopt_generateVertexRemap(remap.data(),
        indices.data(), indices.size(),
        positions.data(), vertices.size(), sizeof(float) * 3);
    std::vector<Vector3> weldedVertices(weldedVertexCount);
    std::vector<float> weldedPositions(weldedVertexCount * 3);
    meshopt_remapIndexBuffer(indices.data(), indices.data(), indices.size(), remap.data());
    meshopt_remapVertexBuffer(weldedPositions.data(), positions.data(),
        vertices.size(), sizeof(float) * 3, remap.data());
    for (size_t i = 0; i < vertices.size(); ++i) {
        if (~0u != remap[i])
            weldedVertices[remap[i]] = vertices[i];
    }

    std::vector<unsigned char> vertexLock;
    if (sharpEdgeDegrees > 0.0) {
        vertexLock.assign(weldedVertexCount, 0);
        markSharpEdgeVertices(weldedVertices, indices,
            sharpEdgeDegrees * (M_PI / 180.0), vertexLock);
    }

    std::vector<unsigned int> decimated(indices.size());
    float resultError = 0.0f;
    decimated.resize(meshopt_simplifyWithAttributes(decimated.data(),
        indices.data(), indices.size(),
        weldedPositions.data(), weldedVertexCount, sizeof(float) * 3,
        nullptr, 0, nullptr, 0,
        vertexLock.empty() ? nullptr : vertexLock.data(),
        decimateTriangleCount * 3, FLT_MAX, meshopt_SimplifyRegularize, &resultError));

    if (decimated.size() < 3 || decimated.size() >= indices.size())
        return false;

    std::vector<size_t> outputIndexOfWelded(weldedVertexCount, std::numeric_limits<size_t>::max());
    std::vector<Vector3> decimatedVertices;
    std::vector<std::vector<size_t>> decimatedTriangles;
    decimatedTriangles.reserve(decimated.size() / 3);
    for (size_t i = 0; i + 2 < decimated.size(); i += 3) {
        std::vector<size_t> triangle(3);
        for (size_t j = 0; j < 3; ++j) {
            const unsigned int weldedIndex = decimated[i + j];
            if (std::numeric_limits<size_t>::max() == outputIndexOfWelded[weldedIndex]) {
                outputIndexOfWelded[weldedIndex] = decimatedVertices.size();
                decimatedVertices.push_back(weldedVertices[weldedIndex]);
            }
            triangle[j] = outputIndexOfWelded[weldedIndex];
        }
        decimatedTriangles.push_back(triangle);
    }

    if (nullptr != stats) {
        ++stats->islandsDecimated;
        stats->trianglesBefore += triangles.size();
        stats->trianglesAfter += decimatedTriangles.size();
    }

#if AUTO_REMESHER_DEBUG
    std::cerr << "Island[" << islandIndex << "]: Decimated " << triangles.size()
              << " triangles to " << decimatedTriangles.size()
              << " (target " << decimateTriangleCount
              << ", island target " << (size_t)islandTargetTriangleCount
              << "), normalized error: " << resultError << std::endl;
#else
    (void)islandIndex;
    (void)resultError;
#endif

    vertices = std::move(decimatedVertices);
    triangles = std::move(decimatedTriangles);
    return true;
}

// RetoPro (round three), for tests only: RETOPRO_CORE_FAULT=<what>:<island, from 0> makes one step of one island
// fail, so that the tests can see what the other islands and the report do then (tests/engine/hard/
// test_core_guides.py, IslandFaults). `resample`: the resampler says that it has no usable mesh; `resample-throw`
// and `extract-throw`: that step throws. No input is known that does any of this by itself. Read once.
static bool injectedFault(const char* what, size_t islandIndex)
{
    static const std::string fault = []() {
        const char* value = std::getenv("RETOPRO_CORE_FAULT");
        return std::string(nullptr == value ? "" : value);
    }();
    return !fault.empty() && fault == std::string(what) + ":" + std::to_string(islandIndex);
}

bool AutoRemesher::resample(std::vector<Vector3>& vertices,
    std::vector<std::vector<size_t>>& triangles,
    double voxelSize,
    double adaptivity,
    double sharpEdgeDegrees,
    double smoothNormalDegrees,
    size_t islandIndex,
    DecimationStats* decimationStats,
    std::atomic<long long>* adaptiveFieldTimeUs,
    const ProgressHandler* progressHandler,
    std::vector<Vector3>* decimatedVerticesOut,
    std::vector<std::vector<size_t>>* decimatedTrianglesOut,
    const std::function<double(const Vector3&, const Vector3&)>* sizing)
{
    auto t_decimateStart = std::chrono::high_resolution_clock::now();
    decimateIfTooDense(vertices, triangles, voxelSize, sharpEdgeDegrees, islandIndex, decimationStats);
    if (nullptr != decimationStats) {
        decimationStats->timeUs += std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::high_resolution_clock::now() - t_decimateStart)
                                       .count();
    }

    if (nullptr != decimatedVerticesOut)
        *decimatedVerticesOut = vertices;
    if (nullptr != decimatedTrianglesOut)
        *decimatedTrianglesOut = triangles;

    auto t_fieldStart = std::chrono::high_resolution_clock::now();
    std::vector<double> vertexTargetLengths;
    if (adaptivity > 0.0 && !vertices.empty()) {
        // A target-length field redistributes the uniform triangle budget.  The
        // field is deliberately computed on the input mesh: IsotropicRemesher
        // propagates it to vertices created by edge splits.
        const double minRatio = 0.35;
        const double maxRatio = 3.0;
        const double epsilon = 1e-12;

        // Do not add face normals directly from parallel workers: adjacent
        // faces write to the same vertex.  Compute faces in parallel, then do
        // the small accumulation pass serially.
        std::vector<Vector3> faceNormals(triangles.size());
        std::vector<double> faceAreas(triangles.size(), 0.0);
        tbb::parallel_for(tbb::blocked_range<size_t>(0, triangles.size()),
            [&](const tbb::blocked_range<size_t>& range) {
                for (size_t i = range.begin(); i != range.end(); ++i) {
                    const auto& tri = triangles[i];
                    faceAreas[i] = Vector3::area(
                        vertices[tri[0]], vertices[tri[1]], vertices[tri[2]]);
                    if (faceAreas[i] > epsilon)
                        faceNormals[i] = Vector3::normal(
                            vertices[tri[0]], vertices[tri[1]], vertices[tri[2]]);
                }
            });

        std::vector<Vector3> normals(vertices.size());
        std::vector<std::vector<size_t>> neighbors(vertices.size());
        for (size_t i = 0; i < triangles.size(); ++i) {
            const auto& tri = triangles[i];
            if (faceAreas[i] <= epsilon)
                continue;
            const Vector3 weightedNormal = faceNormals[i] * faceAreas[i];
            for (size_t j = 0; j < 3; ++j) {
                normals[tri[j]] += weightedNormal;
                neighbors[tri[j]].push_back(tri[(j + 1) % 3]);
                neighbors[tri[j]].push_back(tri[(j + 2) % 3]);
            }
        }
        tbb::parallel_for(tbb::blocked_range<size_t>(0, normals.size()),
            [&](const tbb::blocked_range<size_t>& range) {
                for (size_t i = range.begin(); i != range.end(); ++i) {
                    normals[i].normalize();
                    auto& ring = neighbors[i];
                    std::sort(ring.begin(), ring.end());
                    ring.erase(std::unique(ring.begin(), ring.end()), ring.end());
                }
            });

        // Mean normal variation per unit length is less sensitive to a single
        // bad triangle than the previous maximum-one-ring estimate.
        std::vector<double> vertexCurvature(vertices.size(), 0.0);
        tbb::parallel_for(tbb::blocked_range<size_t>(0, vertices.size()),
            [&](const tbb::blocked_range<size_t>& range) {
                for (size_t v = range.begin(); v != range.end(); ++v) {
                    const auto& ring = neighbors[v];
                    if (ring.empty() || normals[v].lengthSquared() <= epsilon)
                        continue;
                    double weightedCurvature = 0.0;
                    double totalWeight = 0.0;
                    for (const auto& u : ring) {
                        const double length = (vertices[u] - vertices[v]).length();
                        if (length <= epsilon || normals[u].lengthSquared() <= epsilon)
                            continue;
                        double cosine = Vector3::dotProduct(normals[v], normals[u]);
                        cosine = std::max(-1.0, std::min(1.0, cosine));
                        weightedCurvature += std::acos(cosine);
                        totalWeight += length;
                    }
                    if (totalWeight > epsilon)
                        vertexCurvature[v] = weightedCurvature / totalWeight;
                }
            });

        // A percentile reference prevents a few very sharp/noisy vertices from
        // making the rest of the surface appear flat.
        std::vector<double> nonZeroCurvatures;
        nonZeroCurvatures.reserve(vertexCurvature.size());
        for (double curvature : vertexCurvature) {
            if (curvature > epsilon)
                nonZeroCurvatures.push_back(curvature);
        }
        if (!nonZeroCurvatures.empty()) {
            const size_t referenceIndex = (nonZeroCurvatures.size() - 1) * 3 / 4;
            std::nth_element(nonZeroCurvatures.begin(),
                nonZeroCurvatures.begin() + referenceIndex, nonZeroCurvatures.end());
            const double curvatureReference = nonZeroCurvatures[referenceIndex];
            vertexTargetLengths.resize(vertices.size());
            std::vector<double> importance(vertices.size(), 1.0);
            const double strength = std::min(adaptivity, 2.0) * 7.0;
            tbb::parallel_for(tbb::blocked_range<size_t>(0, vertices.size()),
                [&](const tbb::blocked_range<size_t>& range) {
                    for (size_t v = range.begin(); v != range.end(); ++v) {
                        const double normalized = std::min(4.0,
                            vertexCurvature[v] / std::max(curvatureReference, epsilon));
                        importance[v] += strength * normalized * normalized;
                    }
                });

            // Keep integral(area / h^2) equal to the uniform field, which
            // preserves the budget implied by voxelSize while moving triangles
            // from flat regions to detailed ones.
            double totalArea = 0.0;
            double weightedImportance = 0.0;
            for (size_t i = 0; i < triangles.size(); ++i) {
                const auto& tri = triangles[i];
                totalArea += faceAreas[i];
                weightedImportance += faceAreas[i] * (importance[tri[0]] + importance[tri[1]] + importance[tri[2]]) / 3.0;
            }
            if (totalArea > epsilon) {
                const double averageImportance = weightedImportance / totalArea;
                for (size_t v = 0; v < vertices.size(); ++v) {
                    double multiplier = std::sqrt(averageImportance / importance[v]);
                    multiplier = std::max(minRatio, std::min(maxRatio, multiplier));
                    vertexTargetLengths[v] = voxelSize * multiplier;
                }
            } else {
                vertexTargetLengths.clear();
            }
        }
    }
    if (nullptr != adaptiveFieldTimeUs) {
        *adaptiveFieldTimeUs += std::chrono::duration_cast<std::chrono::microseconds>(
            std::chrono::high_resolution_clock::now() - t_fieldStart)
                                    .count();
    }

#if AUTO_REMESHER_DEBUG
    std::cerr << "Island[" << islandIndex << "]: Uniformly remeshing on target edge length: " << voxelSize << std::endl;
#endif
    IsotropicRemesher isotropicRemesher(vertices, triangles);
    if (nullptr != progressHandler && *progressHandler)
        isotropicRemesher.setProgressHandler(*progressHandler);
    isotropicRemesher.setTargetEdgeLength(voxelSize);
    if (!vertexTargetLengths.empty())
        isotropicRemesher.setVertexTargetEdgeLengths(&vertexTargetLengths);
    isotropicRemesher.setSharpEdgeDegrees(sharpEdgeDegrees);
    // Sharp edges stay edges of the working mesh. Upstream only kept their vertices from being collapsed, and
    // three rounds of relaxation and flips wore every crease away before the field saw it.
    isotropicRemesher.setKeepCreases(true);
    isotropicRemesher.setSmoothNormalDegrees(smoothNormalDegrees);
    // Painted sizes and the refinement around small loops: a factor on the target lengths above.
    if (nullptr != sizing && *sizing)
        isotropicRemesher.setSizingFunction(*sizing);
    if (injectedFault("resample-throw", islandIndex))
        throw std::runtime_error("injected fault");
    // RetoPro (round three): the answer of remesh() was dropped here, so nobody learned that an island had kept
    // its input triangles. The two copies are made before either is taken over: if the second one throws, the
    // island is not left with the vertices of one mesh and the triangles of another.
    const bool resampled = isotropicRemesher.remesh() && !injectedFault("resample", islandIndex);
    if (resampled) {
        std::vector<Vector3> remeshedVertices = isotropicRemesher.remeshedVertices();
        std::vector<std::vector<size_t>> remeshedTriangles = isotropicRemesher.remeshedTriangles();
        vertices = std::move(remeshedVertices);
        triangles = std::move(remeshedTriangles);
    }
#if AUTO_REMESHER_DEBUG
    std::cerr << "Island[" << islandIndex << "]: Uniformly remesh done, vertex count: " << vertices.size() << " triangle count: " << triangles.size() << std::endl;
#endif
    return resampled;
}

void AutoRemesher::updateProgress(size_t threadIndex, float progress, const char* status)
{
    if (nullptr == m_progressHandler)
        return;

    std::lock_guard<std::mutex> lock(m_progressMutex);
    if (threadIndex >= m_threadProgress.size())
        return;
    if (nullptr != status && '\0' != status[0])
        m_threadStatus[threadIndex] = status;
    if (progress > m_threadProgress[threadIndex]) {
        m_progressSum += (double)(progress - m_threadProgress[threadIndex])
            * m_threadProgressWeights[threadIndex];
        m_threadProgress[threadIndex] = progress;
    }

    const double overall = parallelPhaseBegin
        + (parallelPhaseEnd - parallelPhaseBegin) * std::min(1.0, std::max(0.0, m_progressSum));

    // Steps now report many times per island, so only wake the UI when the bar
    // would actually move or the status line would change.
    const int permille = (int)(overall * 1000.0);
    const char* islandStatus = m_threadStatus[threadIndex];
    if (permille == m_reportedPermille && islandStatus == m_reportedStatus)
        return;
    m_reportedPermille = permille;
    m_reportedStatus = islandStatus;

    // With several islands in flight, the run as a whole is only as far along as
    // its slowest island, so that is the step worth naming.
    size_t slowest = threadIndex;
    for (size_t i = 0; i < m_threadProgress.size(); ++i) {
        if (m_threadProgress[i] < m_threadProgress[slowest])
            slowest = i;
    }
    const char* name = m_threadStatus[slowest];
    m_progressHandler(m_tag, (float)overall, nullptr != name ? name : "");
}

ProgressHandler AutoRemesher::makeStageProgress(size_t islandIndex, float begin, float end, float stageOrder)
{
    return [this, islandIndex, begin, end, stageOrder,
               lastTime = std::chrono::high_resolution_clock::now(),
               lastName = (const char*)nullptr,
               lastOrder = 0.0f](float fraction, const char* name) mutable {
        const auto now = std::chrono::high_resolution_clock::now();
        if (nullptr != lastName) {
            accumulateStageTime(lastName, lastOrder,
                std::chrono::duration_cast<std::chrono::microseconds>(now - lastTime).count());
        }
        lastTime = now;
        lastName = name;
        lastOrder = stageOrder + fraction;
        updateProgress(islandIndex, begin + (end - begin) * fraction, name);
    };
}

void AutoRemesher::accumulateStageTime(const char* name, float order, long long microseconds)
{
    if (nullptr == name || '\0' == name[0])
        return;
    std::lock_guard<std::mutex> lock(m_stageTimingMutex);
    for (auto& it : m_stageTimes) {
        if (it.name == name) {
            it.microseconds += microseconds;
            return;
        }
    }
    m_stageTimes.push_back({ name, order, microseconds });
}

double AutoRemesher::workingMeshProgressShare()
{
    return parallelPhaseBegin + (parallelPhaseEnd - parallelPhaseBegin) * islandResampleEnd;
}

// Everything that the strokes mean for the working mesh as it is now. None of it depends on what a solve is
// asked for, so it is made once here.
void AutoRemesher::prepareGuides(const DensityField& density, double densityFactor, const LoopRefinement& refinement)
{
    double totalEdge = 0.0;
    size_t edgeCount = 0;
    for (const IslandContext& island : m_islands)
        for (const auto& triangle : island.triangles)
            for (size_t k = 0; k < 3; ++k) {
                totalEdge += (island.vertices[triangle[k]] - island.vertices[triangle[(k + 1) % 3]]).length();
                ++edgeCount;
            }
    m_workingEdgeLength = 0 == edgeCount ? 0.0 : totalEdge / (double)edgeCount;
    m_sizeFactor = 1.0;
    for (IslandContext& island : m_islands) {
        island.strokes.clear();
        island.guides = IslandGuides();
        island.vertexLogSize.clear();
        island.baseEdge = 0.0;
    }
    if (m_guides.empty() || !(m_workingEdgeLength > 0.0))
        return;

    // Flow and Loop strokes: each part goes to the island it lies on, and is projected there.
    bool anyDirection = false;
    for (const GuideStroke& stroke : m_guides)
        anyDirection = anyDirection || GuideStroke::Density != stroke.kind;
    if (anyDirection) {
        TriangleTree tree;
        tree.build(m_isotropicVertices, m_isotropicTriangles);
        std::vector<size_t> faceIsland;
        faceIsland.reserve(m_isotropicTriangles.size());
        for (size_t i = 0; i < m_islands.size(); ++i)
            faceIsland.insert(faceIsland.end(), m_islands[i].triangles.size(), i);
        std::vector<std::vector<GuideStroke>> islandStrokes;
        if (faceIsland.size() == m_isotropicTriangles.size())
            assignStrokesToIslands(tree, faceIsland, m_islands.size(), m_guides, m_workingEdgeLength, &islandStrokes);
        for (size_t i = 0; i < islandStrokes.size(); ++i)
            m_islands[i].strokes = std::move(islandStrokes[i]);
        const double h = m_workingEdgeLength;
        tbb::parallel_for(tbb::blocked_range<size_t>(0, m_islands.size()),
            [&](const tbb::blocked_range<size_t>& range) {
                for (size_t i = range.begin(); i != range.end(); ++i) {
                    IslandContext& island = m_islands[i];
                    if (!island.strokes.empty())
                        prepareIslandGuides(island.vertices, island.triangles, island.strokes, h,
                            island.sharpEdgeDegrees, &island.guides);
                }
            });
    }

    // Painted sizes at the vertices of the working mesh, and the edge that scaling 1 stands for. Paint and
    // refinement have changed the edges of the working mesh; divided by the factor they were made with, they
    // give back the edge that the island would have without strokes.
    std::vector<double> islandArea(m_islands.size(), 0.0), islandWeighted(m_islands.size(), 0.0);
    tbb::parallel_for(tbb::blocked_range<size_t>(0, m_islands.size()),
        [&](const tbb::blocked_range<size_t>& range) {
            for (size_t i = range.begin(); i != range.end(); ++i) {
                IslandContext& island = m_islands[i];
                if (density.empty() && island.refinedLoops.empty())
                    continue;
                const std::vector<Vector3> normals = areaWeightedVertexNormals(island.vertices, island.triangles);
                std::vector<double> factor(island.vertices.size(), 1.0);
                if (!density.empty())
                    island.vertexLogSize.assign(island.vertices.size(), 0.0);
                for (size_t v = 0; v < island.vertices.size(); ++v) {
                    if (!density.empty()) {
                        island.vertexLogSize[v] = density.logSize(island.vertices[v], normals[v]);
                        factor[v] = densityFactor * std::exp(island.vertexLogSize[v]);
                    }
                    for (size_t k : island.refinedLoops)
                        factor[v] = std::min(factor[v], refinement.factor(k, island.vertices[v]));
                }
                // Every edge once, as SurfaceMesh::averageEdgeLength() counts them.
                std::vector<uint64_t> keys;
                keys.reserve(3 * island.triangles.size());
                for (const auto& triangle : island.triangles)
                    for (size_t k = 0; k < 3; ++k)
                        keys.push_back(EdgeSet::key(triangle[k], triangle[(k + 1) % 3]));
                std::sort(keys.begin(), keys.end());
                keys.erase(std::unique(keys.begin(), keys.end()), keys.end());
                // Where the factor is f there are 1 / f^2 times as many edges as without strokes, so every
                // edge counts f^2 times: the average is then the one of the island without strokes.
                double total = 0.0, count = 0.0;
                for (uint64_t key : keys) {
                    const size_t a = (size_t)(key >> 32), b = (size_t)(key & 0xffffffffu);
                    const double edgeFactor = 0.5 * (factor[a] + factor[b]);
                    total += (island.vertices[a] - island.vertices[b]).length() * edgeFactor;
                    count += edgeFactor * edgeFactor;
                }
                island.baseEdge = count > 0.0 ? total / count : 0.0;
                if (density.empty())
                    continue;
                for (const auto& triangle : island.triangles) {
                    const double area = Vector3::area(island.vertices[triangle[0]], island.vertices[triangle[1]], island.vertices[triangle[2]]);
                    const double logSize = (island.vertexLogSize[triangle[0]] + island.vertexLogSize[triangle[1]] + island.vertexLogSize[triangle[2]]) / 3.0;
                    islandArea[i] += area;
                    islandWeighted[i] += area * std::exp(-2.0 * logSize);
                }
            }
        });
    double area = 0.0, weighted = 0.0;
    for (size_t i = 0; i < m_islands.size(); ++i) {
        area += islandArea[i];
        weighted += islandWeighted[i];
    }
    if (area > 0.0 && weighted > 0.0)
        m_sizeFactor = std::sqrt(weighted / area);
}

bool AutoRemesher::remesh()
{
    if (!buildWorkingMesh())
        return false;
    return solve();
}

bool AutoRemesher::buildWorkingMesh()
{
    m_islands.clear();
    m_isotropicVertices.clear();
    m_isotropicTriangles.clear();
    // Validate inputs before any sizing math. In particular a zero target
    // triangle count would divide by zero in initializeVoxelSize().
    const char* invalidInputReason = nullptr;
    if (m_vertices.empty())
        invalidInputReason = "input mesh has no vertices";
    else if (m_triangles.empty())
        invalidInputReason = "input mesh has no triangles";
    else if (0 == m_targetTriangleCount)
        invalidInputReason = "target triangle count must be greater than zero";
    if (nullptr != invalidInputReason) {
        std::cerr << "Invalid remesh input: " << invalidInputReason << std::endl;
        if (nullptr != m_progressHandler)
            m_progressHandler(m_tag, 1.0, invalidInputReason);
        return false;
    }
    auto t_start = std::chrono::high_resolution_clock::now();

    // Each label names the step that is about to run, not the one that just
    // finished, so the status line matches what the process is actually doing.
    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, 0.0f, "Computing voxel size");
    auto t_voxelStart = std::chrono::high_resolution_clock::now();
    initializeVoxelSize();
    auto t_voxelEnd = std::chrono::high_resolution_clock::now();

    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, 0.01f, "Splitting mesh into islands");
    std::vector<std::vector<std::vector<size_t>>> trianglesIslands;
    auto t_splitStart = std::chrono::high_resolution_clock::now();
    MeshSeparator::splitToIslands(m_triangles, trianglesIslands);
    auto t_afterSplit = std::chrono::high_resolution_clock::now();

    if (trianglesIslands.empty()) {
        std::cerr << "Input mesh is empty" << std::endl;
        if (nullptr != m_progressHandler)
            m_progressHandler(m_tag, 1.0, "Input mesh is empty");
        return false;
    }

#if AUTO_REMESHER_DEBUG
    std::cerr << "Split to islands: " << trianglesIslands.size() << std::endl;
#endif

    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, 0.02f, "Building island contexts");
    // Islands are compacted independently of each other, and writing into a
    // pre-sized vector by index keeps them in the original order.
    std::vector<IslandContext> islandContexes(trianglesIslands.size());
    tbb::parallel_for(tbb::blocked_range<size_t>(0, trianglesIslands.size()),
        [&](const tbb::blocked_range<size_t>& range) {
            for (size_t islandIndex = range.begin(); islandIndex != range.end(); ++islandIndex) {
                const auto& island = trianglesIslands[islandIndex];
                IslandContext& context = islandContexes[islandIndex];
                context.triangles.reserve(island.size());
                std::unordered_map<size_t, size_t> oldToNewVertexMap;
                oldToNewVertexMap.reserve(island.size() * 2);
                for (const auto& face : island) {
                    std::vector<size_t> triangle;
                    triangle.reserve(3);
                    for (size_t i = 0; i < 3; ++i) {
                        auto insertResult = oldToNewVertexMap.insert({ face[i], context.vertices.size() });
                        if (insertResult.second)
                            context.vertices.push_back(m_vertices[face[i]]);
                        triangle.push_back(insertResult.first->second);
                    }
                    context.triangles.push_back(std::move(triangle));
                }

                context.voxelSize = m_voxelSize;
                context.adaptivity = m_adaptivity;
                context.sharpEdgeDegrees = m_sharpEdgeDegrees;
                context.smoothNormalDegrees = m_smoothNormalDegrees;
                context.inputTriangles = context.triangles.size();
                context.inputArea = calculateMeshArea(context.vertices, context.triangles);
            }
        });
    auto t_buildEnd = std::chrono::high_resolution_clock::now();
    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, parallelPhaseBegin, "Remeshing uniformly");

    // Painted sizes. One factor for all islands keeps the number of triangles: paint that covers a whole island
    // must take triangles from the others, which a factor per island would undo.
    const DensityField density(m_guides);
    double densityFactor = 1.0;
    if (!density.empty()) {
        std::vector<double> islandArea(islandContexes.size(), 0.0), islandWeighted(islandContexes.size(), 0.0);
        tbb::parallel_for(tbb::blocked_range<size_t>(0, islandContexes.size()),
            [&](const tbb::blocked_range<size_t>& range) {
                for (size_t i = range.begin(); i != range.end(); ++i)
                    accumulatePaintedDensity(islandContexes[i].vertices, islandContexes[i].triangles,
                        density, m_voxelSize, &islandArea[i], &islandWeighted[i]);
            });
        double area = 0.0, weighted = 0.0;
        for (size_t i = 0; i < islandContexes.size(); ++i) {
            area += islandArea[i];
            weighted += islandWeighted[i];
        }
        if (area > 0.0 && weighted > 0.0)
            densityFactor = std::sqrt(weighted / area);
    }
    // Small closed loops ask for a finer working mesh around them, on the island they lie on only.
    const LoopRefinement refinement(m_guides, m_voxelSize);
    if (!refinement.empty()) {
        if (1 == islandContexes.size()) {
            for (size_t k = 0; k < refinement.loopCount(); ++k)
                islandContexes[0].refinedLoops.push_back(k);
        } else {
            std::vector<Vector3> mergedVertices;
            std::vector<std::vector<size_t>> mergedTriangles;
            std::vector<size_t> faceIsland;
            for (size_t i = 0; i < islandContexes.size(); ++i) {
                const size_t offset = mergedVertices.size();
                mergedVertices.insert(mergedVertices.end(), islandContexes[i].vertices.begin(), islandContexes[i].vertices.end());
                for (const auto& triangle : islandContexes[i].triangles) {
                    mergedTriangles.push_back({ triangle[0] + offset, triangle[1] + offset, triangle[2] + offset });
                    faceIsland.push_back(i);
                }
            }
            TriangleTree tree;
            tree.build(mergedVertices, mergedTriangles);
            for (size_t k = 0; k < refinement.loopCount(); ++k) {
                std::vector<char> touched(islandContexes.size(), 0);
                for (const Vector3& point : refinement.loopPoints(k)) {
                    const TriangleTree::Hit hit = tree.nearest(point);
                    if (TriangleTree::npos != hit.face)
                        touched[faceIsland[hit.face]] = 1;
                }
                for (size_t i = 0; i < touched.size(); ++i)
                    if (touched[i])
                        islandContexes[i].refinedLoops.push_back(k);
            }
        }
    }
    std::vector<SizingFunction> islandSizing(islandContexes.size());
    for (size_t i = 0; i < islandContexes.size(); ++i) {
        const std::vector<size_t>& loops = islandContexes[i].refinedLoops;
        if (density.empty() && loops.empty())
            continue;
        islandSizing[i] = [&density, densityFactor, &refinement, loops](const Vector3& position, const Vector3& normal) {
            double factor = density.empty() ? 1.0 : densityFactor * std::exp(density.logSize(position, normal));
            for (size_t k : loops)
                factor = std::min(factor, refinement.factor(k, position));
            return factor;
        };
    }

    std::atomic<long long> resampleTime(0);
    std::atomic<long long> adaptiveFieldTime(0);
    DecimationStats decimationStats;

    {
        m_threadProgressWeights.assign(islandContexes.size(), 1.0f);
        for (size_t i = 0; i < islandContexes.size(); ++i) {
            if (!m_triangles.empty())
                m_threadProgressWeights[i] = (float)(((double)islandContexes[i].triangles.size() / m_triangles.size()));
        }
        m_threadProgress.assign(islandContexes.size(), 0.0f);
        m_threadStatus.assign(islandContexes.size(), nullptr);
        m_progressSum = 0.0;

        struct IsotropicPhase {
            IsotropicPhase(std::vector<IslandContext>* contexts,
                AutoRemesher* remesher,
                std::atomic<long long>* resampleTime,
                std::atomic<long long>* adaptiveFieldTime,
                DecimationStats* decimationStats,
                std::vector<std::vector<Vector3>>* islandVertices,
                std::vector<std::vector<std::vector<size_t>>>* islandTriangles,
                std::vector<std::vector<Vector3>>* decimatedIslandVertices,
                std::vector<std::vector<std::vector<size_t>>>* decimatedIslandTriangles,
                const std::vector<SizingFunction>* sizing)
                : m_sizing(sizing)
                , m_contexts(contexts)
                , m_remesher(remesher)
                , m_resampleTime(resampleTime)
                , m_adaptiveFieldTime(adaptiveFieldTime)
                , m_decimationStats(decimationStats)
                , m_islandVertices(islandVertices)
                , m_islandTriangles(islandTriangles)
                , m_decimatedIslandVertices(decimatedIslandVertices)
                , m_decimatedIslandTriangles(decimatedIslandTriangles)
            {
            }

            void operator()(const tbb::blocked_range<size_t>& range) const
            {
                for (size_t i = range.begin(); i != range.end(); ++i) {
                    auto& ctx = (*m_contexts)[i];

                    m_remesher->updateProgress(i, 0.0f, "Remeshing uniformly");
                    const ProgressHandler isotropicProgress = m_remesher->makeStageProgress(i,
                        0.0f, islandResampleEnd, -1.0f);

                    auto t0 = std::chrono::high_resolution_clock::now();
                    // RetoPro (round three): an island whose resampling fails or throws keeps its triangles and
                    // says so; before, the failure was not noticed, and an exception ended the whole run (it
                    // left parallel_for), where the parameterizer's ends its own island only.
                    ctx.resampleFailed = false;
                    ctx.workingMessage.clear();
                    std::string why;
                    bool resampled = false;
                    try {
                        resampled = resample(ctx.vertices, ctx.triangles, ctx.voxelSize, ctx.adaptivity, ctx.sharpEdgeDegrees, ctx.smoothNormalDegrees, i, m_decimationStats,
                            m_adaptiveFieldTime, &isotropicProgress,
                            &(*m_decimatedIslandVertices)[i], &(*m_decimatedIslandTriangles)[i],
                            &(*m_sizing)[i]);
                    } catch (const std::exception& e) {
                        why = std::string(" (") + e.what() + ")";
                    } catch (...) {
                        why = " (unknown error)";
                    }
                    if (!resampled) {
                        ctx.resampleFailed = true;
                        ctx.workingMessage = "the working mesh could not be resampled" + why + ": solved on the input triangles";
                        if (verboseLog())
                            std::cerr << "Island " << (i + 1) << ": " << ctx.workingMessage << std::endl;
                    }
                    auto t1 = std::chrono::high_resolution_clock::now();
                    *m_resampleTime += std::chrono::duration_cast<std::chrono::microseconds>(t1 - t0).count();

                    (*m_islandVertices)[i] = ctx.vertices;
                    (*m_islandTriangles)[i] = ctx.triangles;

                    m_remesher->updateProgress(i, islandResampleEnd);
                }
            }

        private:
            const std::vector<SizingFunction>* m_sizing = nullptr;
            std::vector<IslandContext>* m_contexts = nullptr;
            AutoRemesher* m_remesher = nullptr;
            std::atomic<long long>* m_resampleTime = nullptr;
            std::atomic<long long>* m_adaptiveFieldTime = nullptr;
            DecimationStats* m_decimationStats = nullptr;
            std::vector<std::vector<Vector3>>* m_islandVertices = nullptr;
            std::vector<std::vector<std::vector<size_t>>>* m_islandTriangles = nullptr;
            std::vector<std::vector<Vector3>>* m_decimatedIslandVertices = nullptr;
            std::vector<std::vector<std::vector<size_t>>>* m_decimatedIslandTriangles = nullptr;
        };

        auto mergeIslands = [](const std::vector<std::vector<Vector3>>& islandVertices,
                                const std::vector<std::vector<std::vector<size_t>>>& islandTriangles,
                                std::vector<Vector3>& mergedVertices,
                                std::vector<std::vector<size_t>>& mergedTriangles) {
            for (size_t i = 0; i < islandVertices.size(); ++i) {
                const size_t vertexOffset = mergedVertices.size();
                mergedVertices.insert(mergedVertices.end(),
                    islandVertices[i].begin(), islandVertices[i].end());
                for (const auto& triangle : islandTriangles[i]) {
                    std::vector<size_t> offsetTriangle;
                    offsetTriangle.reserve(triangle.size());
                    for (const size_t index : triangle)
                        offsetTriangle.push_back(index + vertexOffset);
                    mergedTriangles.push_back(std::move(offsetTriangle));
                }
            }
        };

        m_isotropicVertices.clear();
        m_isotropicTriangles.clear();
        m_decimatedVertices.clear();
        m_decimatedTriangles.clear();
        std::vector<std::vector<Vector3>> isotropicIslandVertices(islandContexes.size());
        std::vector<std::vector<std::vector<size_t>>> isotropicIslandTriangles(islandContexes.size());
        std::vector<std::vector<Vector3>> decimatedIslandVertices(islandContexes.size());
        std::vector<std::vector<std::vector<size_t>>> decimatedIslandTriangles(islandContexes.size());
        tbb::parallel_for(tbb::blocked_range<size_t>(0, islandContexes.size()),
            IsotropicPhase(&islandContexes, this, &resampleTime, &adaptiveFieldTime,
                &decimationStats,
                &isotropicIslandVertices, &isotropicIslandTriangles,
                &decimatedIslandVertices, &decimatedIslandTriangles, &islandSizing));
        mergeIslands(isotropicIslandVertices, isotropicIslandTriangles,
            m_isotropicVertices, m_isotropicTriangles);
        m_decimated = decimationStats.islandsDecimated.load() > 0;
        if (m_decimated) {
            mergeIslands(decimatedIslandVertices, decimatedIslandTriangles,
                m_decimatedVertices, m_decimatedTriangles);
        }
    }
    m_islands = std::move(islandContexes);
    prepareGuides(density, densityFactor, refinement);
    auto t_isotropicEnd = std::chrono::high_resolution_clock::now();

    const auto elapsedUs = [](const std::chrono::high_resolution_clock::time_point& from,
                               const std::chrono::high_resolution_clock::time_point& to) {
        return std::chrono::duration_cast<std::chrono::microseconds>(to - from).count();
    };
    const auto milliseconds = [](long long microseconds) {
        std::ostringstream value;
        value.setf(std::ios::fixed);
        value.precision(1);
        value << (double)microseconds / 1000.0 << " ms";
        return value.str();
    };
    m_buildReport.clear();
    {
        std::ostringstream line;
        auto phase = [&](const char* name, long long microseconds) {
            line.str(std::string());
            line << name << ": " << milliseconds(microseconds);
            m_buildReport.push_back(line.str());
        };
        line << "Islands: " << m_islands.size() << ", input triangles: " << m_triangles.size();
        m_buildReport.push_back(line.str());
        phase("Compute voxel size", elapsedUs(t_voxelStart, t_voxelEnd));
        phase("Split into islands", elapsedUs(t_splitStart, t_afterSplit));
        phase("Build island contexts", elapsedUs(t_afterSplit, t_buildEnd));
        line.str(std::string());
        const long long t_decimateUs = decimationStats.timeUs.load();
        if (decimationStats.islandsDecimated.load() > 0) {
            line << "Mesh simplifier: RAN on " << decimationStats.islandsDecimated.load() << " of "
                 << decimationStats.islandsConsidered.load() << " islands, "
                 << decimationStats.trianglesBefore.load() << " -> "
                 << decimationStats.trianglesAfter.load() << " triangles, "
                 << milliseconds(t_decimateUs);
        } else {
            line << "Mesh simplifier: SKIPPED (no island above "
                 << (long long)decimateTriggerRatio << "x target triangle count), "
                 << milliseconds(t_decimateUs);
        }
        m_buildReport.push_back(line.str());
        phase("Adaptive target length field (accumulated)", adaptiveFieldTime.load());
        phase("Isotropic remesh (accumulated)", resampleTime.load() - t_decimateUs - adaptiveFieldTime.load());
        phase("Isotropic phase wall clock", elapsedUs(t_buildEnd, t_isotropicEnd));
        phase("Working mesh total", elapsedUs(t_start, t_isotropicEnd));
    }
    return true;
}

bool AutoRemesher::solve()
{
    if (m_islands.empty())
        return false;
    auto t_isotropicEnd = std::chrono::high_resolution_clock::now();
    std::vector<IslandContext>& islandContexes = m_islands;
    m_remeshedVertices.clear();
    m_remeshedQuads.clear();
    {
        // Every solve starts where the working mesh ended: each island has done its resampling share.
        std::lock_guard<std::mutex> lock(m_progressMutex);
        m_threadProgress.assign(islandContexes.size(), islandResampleEnd);
        m_threadStatus.assign(islandContexes.size(), nullptr);
        m_progressSum = 0.0;
        for (size_t i = 0; i < islandContexes.size() && i < m_threadProgressWeights.size(); ++i)
            m_progressSum += (double)islandResampleEnd * m_threadProgressWeights[i];
        m_reportedPermille = -1;
        m_reportedStatus = nullptr;
    }
    {
        std::lock_guard<std::mutex> lock(m_stageTimingMutex);
        m_stageTimes.clear();
    }

    class ParameterizationThread {
    public:
        size_t islandIndex = 0;
        IslandContext* island = nullptr;
        std::unique_ptr<Parameterizer> parameterizer;
        std::unique_ptr<QuadExtractor> remesher;
        AutoRemesher* autoRemesher = nullptr;
        std::vector<std::vector<Vector2>> capturedUvs;
        std::vector<std::vector<Vector2>> capturedOriginalUvs;
        std::vector<uint8_t> capturedExtractedConnectionMoved;
        std::vector<Vector3> capturedSingularVertices;
        std::vector<size_t> capturedSingularVertexIndices;
        std::vector<std::pair<Vector3, Vector3>> capturedExtractedConnections;
        std::string message;
        SolveGuides solveGuides;
        std::vector<HeldCurve> heldCurves; // the embedded loops and the creases of the island
        bool sharpEdgesDropped = false; // the island was solved without its sharp edges: its cover was unusable
    };

    std::vector<ParameterizationThread> parameterizationThreads(islandContexes.size());
    for (size_t i = 0; i < islandContexes.size(); ++i) {
        auto& thread = parameterizationThreads[i];
        auto& context = islandContexes[i];
        thread.islandIndex = i;
        thread.island = &context;
        thread.autoRemesher = this;
    }

    class SurfaceParameterizer {
    public:
        SurfaceParameterizer(std::vector<ParameterizationThread>* parameterizationThreads,
            std::atomic<long long>* parameterizeTime,
            std::atomic<long long>* extractTime)
            : m_parameterizationThreads(parameterizationThreads)
            , m_parameterizeTime(parameterizeTime)
            , m_extractTime(extractTime)
        {
        }

        void operator()(const tbb::blocked_range<size_t>& range) const
        {
            for (size_t i = range.begin(); i != range.end(); ++i) {
                auto& thread = (*m_parameterizationThreads)[i];

                auto t0 = std::chrono::high_resolution_clock::now();

                // With loops the solve runs on the working mesh that has them embedded: the same triangles,
                // some vertices moved onto the strokes.
                const AutoRemesher& owner = *thread.autoRemesher;
                const IslandGuides& islandGuides = thread.island->guides;
                const bool flowAndLoops = owner.m_guideStrength > 0.0 && islandGuides.any();
                const bool embedded = flowAndLoops && islandGuides.vertices.size() == thread.island->vertices.size();
                const auto& vertices = embedded ? islandGuides.vertices : thread.island->vertices;
                const auto& triangles = thread.island->triangles;
                bool guided = false;
                thread.solveGuides = SolveGuides();
                if (flowAndLoops) {
                    thread.solveGuides.strength = owner.m_guideStrength;
                    thread.solveGuides.faces = islandGuides.faces.empty() ? nullptr : &islandGuides.faces;
                    thread.solveGuides.loopEdges = embedded ? &islandGuides.loopEdges : nullptr;
                    guided = true;
                }
                if (thread.island->vertexLogSize.size() == vertices.size() && !vertices.empty()) {
                    thread.solveGuides.vertexLogSize = &thread.island->vertexLogSize;
                    thread.solveGuides.sizeFactor = owner.m_sizeFactor;
                    guided = true;
                }
                if (thread.island->baseEdge > 0.0) {
                    thread.solveGuides.baseEdge = thread.island->baseEdge;
                    guided = true;
                }

                if (vertices.empty() || triangles.empty()) {
                    // Still retire the island, otherwise its share of the bar
                    // is never filled in and the total stalls short of the end.
                    thread.autoRemesher->updateProgress(thread.islandIndex, 1.0f);
                    continue;
                }

                thread.autoRemesher->updateProgress(thread.islandIndex, islandResampleEnd);
                // RetoPro: when the cover of an island is unusable (Parameterizer::coverIsUsable: far more
                // quads than asked for, the sign of a solve with more hard edges than it can honour), or the
                // solve was given up because its constraints could not be eliminated within the limit
                // (constraintsOverflowed), the island is solved once more without sharp edges, and says so
                // (sharpEdgesDropped). When that cover is unusable too, the island fails with a message, as
                // it does when the solve fails.
                double sharpEdgeDegrees = thread.island->sharpEdgeDegrees;
                bool parameterizeSucceeded = true;
                bool hadHardEdges = false;
                thread.sharpEdgesDropped = false;
                // Review round two, finding HC2-4: an elimination that was given up is not tried again on the
                // same working mesh with the same guide settings. Every solve of the count fit repeated it (4 to
                // 5 s each on a rough mesh of 40 000 working triangles at 15 degrees) before it fell back.
                const bool overflowKnown = thread.island->coverOverflowed && sharpEdgeDegrees < 180.0
                    && thread.island->coverOverflowEmbedded == embedded
                    && thread.island->coverOverflowStrength == owner.m_guideStrength
                    && thread.island->coverOverflowAnisotropy == owner.m_anisotropy;
                if (overflowKnown) {
                    hadHardEdges = true;
                    sharpEdgeDegrees = 180.0;
                    if (verboseLog())
                        std::cerr << "Island " << (thread.islandIndex + 1)
                                  << ": the cover solve was given up on this working mesh before, sharp edges are left out" << std::endl;
                }
                for (int attempt = 0; attempt < 2; ++attempt) {
                parameterizeSucceeded = true;
                thread.message.clear();
                thread.parameterizer = std::make_unique<Parameterizer>(&vertices,
                    &triangles,
                    nullptr);
                thread.parameterizer->setProgressHandler(
                    thread.autoRemesher->makeStageProgress(thread.islandIndex,
                        islandResampleEnd, islandParameterizeEnd, 0.0f));
                if (thread.autoRemesher->m_scaling > 0.0)
                    thread.parameterizer->setScaling(thread.autoRemesher->m_scaling);
                thread.parameterizer->setGradientAdaptivity(thread.island->adaptivity);
                thread.parameterizer->setAnisotropy(thread.autoRemesher->m_anisotropy);
                thread.parameterizer->setSharpEdgeDegrees(sharpEdgeDegrees);
                thread.parameterizer->setGuides(guided ? &thread.solveGuides : nullptr);
                try {
                    parameterizeSucceeded = thread.parameterizer->parameterize();
                } catch (const std::exception& e) {
                    // A pathological island must not abort the whole remesh,
                    // so log the parameterizer failure and skip its quads.
                    parameterizeSucceeded = false;
                    thread.message = std::string("parameterization failed: ") + e.what();
                    if (verboseLog())
                        std::cerr << "Island " << (thread.islandIndex + 1)
                                  << ": parameterization failed (" << e.what()
                                  << "), skipping this island." << std::endl;
                } catch (...) {
                    parameterizeSucceeded = false;
                    thread.message = "parameterization failed";
                    if (verboseLog())
                        std::cerr << "Island " << (thread.islandIndex + 1)
                                  << ": parameterization failed (unknown error), skipping this island." << std::endl;
                }
                const bool overflowed = !parameterizeSucceeded && thread.parameterizer->constraintsOverflowed();
                if (parameterizeSucceeded && verboseLog())
                    std::cerr << "Island " << (thread.islandIndex + 1) << ": the cover holds "
                              << thread.parameterizer->coverQuads() << " quads for "
                              << thread.parameterizer->expectedQuads() << " asked, hard edges "
                              << thread.parameterizer->hardEdgeShare() << " of the inner edges, sharp angle "
                              << sharpEdgeDegrees << ", rounded " << thread.parameterizer->roundings()
                              << " time(s), " << thread.parameterizer->eliminationCoefficients() << " coefficients"
                              << (thread.parameterizer->coverIsUsable() ? "" : ": unusable") << std::endl;
                if (overflowed && verboseLog())
                    std::cerr << "Island " << (thread.islandIndex + 1) << ": the cover solve was given up after "
                              << thread.parameterizer->eliminationCoefficients() << " coefficients, hard edges "
                              << thread.parameterizer->hardEdgeShare() << " of the inner edges, sharp angle "
                              << sharpEdgeDegrees << std::endl;
                if (parameterizeSucceeded && thread.parameterizer->coverIsUsable())
                    break;
                if (!parameterizeSucceeded && !overflowed)
                    break;
                parameterizeSucceeded = false;
                thread.message = overflowed ? "the quad cover has more hard edges than a solve can hold" : "the quad cover is unusable";
                if (sharpEdgeDegrees >= 180.0)
                    break;
                hadHardEdges = thread.parameterizer->hardEdgeShare() > 0.0;
                if (overflowed && hadHardEdges) {
                    thread.island->coverOverflowed = true;
                    thread.island->coverOverflowEmbedded = embedded;
                    thread.island->coverOverflowStrength = owner.m_guideStrength;
                    thread.island->coverOverflowAnisotropy = owner.m_anisotropy;
                }
                sharpEdgeDegrees = 180.0;
                }
                thread.sharpEdgesDropped = parameterizeSucceeded && hadHardEdges && sharpEdgeDegrees >= 180.0
                    && thread.island->sharpEdgeDegrees < 180.0;
                if (thread.sharpEdgesDropped && verboseLog())
                    std::cerr << "Island " << (thread.islandIndex + 1) << ": solved without its sharp edges" << std::endl;

                auto t1 = std::chrono::high_resolution_clock::now();
                *m_parameterizeTime += std::chrono::duration_cast<std::chrono::microseconds>(t1 - t0).count();

                if (!parameterizeSucceeded && thread.message.empty())
                    thread.message = "parameterization failed";
                if (parameterizeSucceeded) {
                    thread.autoRemesher->updateProgress(thread.islandIndex, islandParameterizeEnd);
                    std::unique_ptr<std::vector<std::vector<Vector2>>> uvs = thread.parameterizer->takeTriangleUvs();
                    if (uvs) {
                        // Save a copy of UVs for the [param] preview overlay
                        thread.capturedUvs = *uvs;
                        thread.capturedOriginalUvs = thread.parameterizer->originalTriangleUvs();
                    }
                    // Capture singular vertex positions for the [param] preview
                    thread.capturedSingularVertices = thread.parameterizer->singularVertexPositions();
                    thread.capturedSingularVertexIndices = thread.parameterizer->singularVertexIndices();
                    thread.remesher = std::make_unique<QuadExtractor>(&vertices,
                        &triangles,
                        uvs.get());
                    thread.remesher->setOriginalTriangleUvs(&thread.capturedOriginalUvs);
                    thread.remesher->setSingularVertices(&thread.capturedSingularVertexIndices);
                    // Output vertices stay on the embedded loops and on the creases of the working mesh.
                    thread.heldCurves.clear();
                    if (embedded)
                        thread.heldCurves = islandGuides.loopCurves;
                    collectFeatureCurves(vertices, triangles, sharpEdgeDegrees, &thread.heldCurves);
                    thread.remesher->setHeldCurves(thread.heldCurves.empty() ? nullptr : &thread.heldCurves);
                    thread.remesher->setOpeningRules(owner.m_keepOpenings, owner.m_hasCutPlane ? owner.m_cutPlane : nullptr);
                    thread.remesher->setProgressHandler(
                        thread.autoRemesher->makeStageProgress(thread.islandIndex,
                            islandParameterizeEnd, 1.0f, 1.0f));
                    // RetoPro (round three): an exception in the extraction of one island ends that island, as
                    // one in its parameterization does. It used to leave parallel_for and end the whole solve.
                    bool extracted = false;
                    std::string why;
                    try {
                        if (injectedFault("extract-throw", thread.islandIndex))
                            throw std::runtime_error("injected fault");
                        extracted = thread.remesher->extract();
                    } catch (const std::exception& e) {
                        why = std::string(": ") + e.what();
                    } catch (...) {
                        why = ": unknown error";
                    }
                    if (!extracted) {
                        thread.remesher.reset();
                        thread.message = "quad extraction failed" + why;
                        if (verboseLog())
                            std::cerr << "Island " << (thread.islandIndex + 1) << ": " << thread.message << std::endl;
                    } else {
                        thread.capturedExtractedConnections = thread.remesher->extractedConnections();
                        thread.capturedExtractedConnectionMoved = thread.remesher->extractedConnectionMoved();
                    }
                }
                thread.autoRemesher->updateProgress(thread.islandIndex, 1.0f);
                auto t2 = std::chrono::high_resolution_clock::now();
                *m_extractTime += std::chrono::duration_cast<std::chrono::microseconds>(t2 - t1).count();
            }
        }

    private:
        std::vector<ParameterizationThread>* m_parameterizationThreads = nullptr;
        std::atomic<long long>* m_parameterizeTime = nullptr;
        std::atomic<long long>* m_extractTime = nullptr;
    };
    std::atomic<long long> parameterizeTimeAccumulated(0);
    std::atomic<long long> extractTimeAccumulated(0);

    tbb::parallel_for(tbb::blocked_range<size_t>(0, parameterizationThreads.size()),
        SurfaceParameterizer(&parameterizationThreads,
            &parameterizeTimeAccumulated,
            &extractTimeAccumulated));
    auto t_parallelEnd = std::chrono::high_resolution_clock::now();

    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, parallelPhaseEnd, "Merging mesh islands");

    // Merge isotropic UVs from all islands (for [param] preview)
    m_isotropicTriangleUvs.clear();
    m_isotropicOriginalTriangleUvs.clear();
    for (size_t i = 0; i < parameterizationThreads.size(); ++i) {
        auto& thread = parameterizationThreads[i];
        if (thread.capturedUvs.empty())
            continue;
        m_isotropicTriangleUvs.insert(m_isotropicTriangleUvs.end(),
            thread.capturedUvs.begin(), thread.capturedUvs.end());
        m_isotropicOriginalTriangleUvs.insert(m_isotropicOriginalTriangleUvs.end(),
            thread.capturedOriginalUvs.begin(), thread.capturedOriginalUvs.end());
    }

    // Merge singular vertex positions from all islands (for [param] preview)
    m_isotropicSingularVertices.clear();
    for (size_t i = 0; i < parameterizationThreads.size(); ++i) {
        auto& thread = parameterizationThreads[i];
        if (thread.capturedSingularVertices.empty())
            continue;
        m_isotropicSingularVertices.insert(m_isotropicSingularVertices.end(),
            thread.capturedSingularVertices.begin(), thread.capturedSingularVertices.end());
    }

    // Merge the raw quad-extraction connections for the [param] preview.
    m_isotropicExtractedConnections.clear();
    m_isotropicExtractedConnectionMoved.clear();
    for (const auto& thread : parameterizationThreads) {
        m_isotropicExtractedConnections.insert(m_isotropicExtractedConnections.end(),
            thread.capturedExtractedConnections.begin(), thread.capturedExtractedConnections.end());
        m_isotropicExtractedConnectionMoved.resize(m_isotropicExtractedConnections.size()
                - thread.capturedExtractedConnections.size(),
            0);
        m_isotropicExtractedConnectionMoved.insert(m_isotropicExtractedConnectionMoved.end(),
            thread.capturedExtractedConnectionMoved.begin(),
            thread.capturedExtractedConnectionMoved.end());
        m_isotropicExtractedConnectionMoved.resize(m_isotropicExtractedConnections.size(), 0);
    }
    for (size_t i = 0; i < parameterizationThreads.size(); ++i) {
        auto& thread = parameterizationThreads[i];
        if (nullptr == thread.remesher)
            continue;
        const auto& quads = thread.remesher->remeshedQuads();
        if (quads.empty())
            continue;
        const auto& vertices = thread.remesher->remeshedVertices();
        size_t vertexStartIndex = m_remeshedVertices.size();
        m_remeshedVertices.reserve(m_remeshedVertices.size() + vertices.size());
        for (const auto& it : vertices) {
            m_remeshedVertices.push_back(it);
        }
        for (const auto& it : quads) {
            std::vector<size_t> quad;
            quad.reserve(it.size());
            for (const auto& v : it)
                quad.push_back(vertexStartIndex + v);
            m_remeshedQuads.push_back(quad);
        }
    }

    auto t_mergeEnd = std::chrono::high_resolution_clock::now();

    for (size_t i = 0; i < parameterizationThreads.size(); ++i) {
        IslandContext& island = islandContexes[i];
        const auto& thread = parameterizationThreads[i];
        island.outputFaces = nullptr == thread.remesher ? 0 : thread.remesher->remeshedQuads().size();
        island.failed = 0 == island.outputFaces;
        island.message = thread.message;
        if (island.failed && island.message.empty())
            island.message = "no faces were extracted";
        island.sharpEdgesDropped = !island.failed && thread.sharpEdgesDropped;
        if (island.sharpEdgesDropped)
            island.message = "solved without sharp edges: the quad cover with them was unusable";
        if (island.resampleFailed)
            island.message = island.message.empty() ? island.workingMessage : island.message + "; " + island.workingMessage;
    }

    const auto elapsedUs = [](const std::chrono::high_resolution_clock::time_point& from,
                               const std::chrono::high_resolution_clock::time_point& to) {
        return std::chrono::duration_cast<std::chrono::microseconds>(to - from).count();
    };
    m_phaseReport = m_buildReport;
    {
        std::ostringstream line;
        const auto milliseconds = [](long long microseconds) {
            std::ostringstream value;
            value.setf(std::ios::fixed);
            value.precision(1);
            value << (double)microseconds / 1000.0 << " ms";
            return value.str();
        };
        auto phase = [&](const char* name, long long microseconds) {
            line.str(std::string());
            line << name << ": " << milliseconds(microseconds);
            m_phaseReport.push_back(line.str());
        };
        phase("Parameterize (accumulated)", parameterizeTimeAccumulated.load());
        phase("Quad extract (accumulated)", extractTimeAccumulated.load());
        {
            std::lock_guard<std::mutex> lock(m_stageTimingMutex);
            std::sort(m_stageTimes.begin(), m_stageTimes.end(),
                [](const StageTime& first, const StageTime& second) {
                    return first.order < second.order;
                });
            for (const auto& it : m_stageTimes) {
                line.str(std::string());
                line << "    " << it.name << ": " << milliseconds(it.microseconds);
                m_phaseReport.push_back(line.str());
            }
        }
        phase("Parameterize phase wall clock", elapsedUs(t_isotropicEnd, t_parallelEnd));
        phase("Merge islands", elapsedUs(t_parallelEnd, t_mergeEnd));
        phase("Solve total", elapsedUs(t_isotropicEnd, t_mergeEnd));
    }

    if (verboseLog()) {
        for (const auto& line : m_phaseReport)
            std::cerr << line << std::endl;
    }

    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, 1.0, "Done");

    return true;
}

}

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
#include <AutoRemesher/IsotropicRemesher>
#include <AutoRemesher/Log>
#include <AutoRemesher/MeshSeparator>
#include <AutoRemesher/Parameterizer>
#include <AutoRemesher/QuadExtractor>
#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <exception>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <memory>
#include <mutex>
#include <queue>
#include <sstream>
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

    // buildWorkingMesh() and solve() each report 0..1.  Within solve(), an
    // island's own 0..1 splits between parameterization and quad extraction
    // by the measured cost of each on a typical model (upstream's 0.33 and 0.50
    // of the whole run).  The phase report prints the real accumulated times.
    const float islandParameterizeEnd = 0.40f;
    // Quad extraction runs from islandParameterizeEnd to 1.0.

    const double decimateTriggerRatio = 8.0;
    const double decimateTargetRatio = 4.0;

    // RetoPro: a parameterization can come out far out of scale when its constraints contradict each other.
    // With a sharp angle near 0 every edge of the working mesh is a sharp edge: the frame field is locked
    // face by face and every edge is asked to be an integer line. The cover then returns hundreds of integer
    // lines through each triangle (a cube, 2000 quads wanted: about 700000 cross points) or values without
    // bound, and the extractor, which walks every line of every triangle, does not come back.
    // A sound cover has 4 to 8 cells per triangle, because the working mesh is built with two triangles per
    // quad, and about 12 when count fitting asks for four times the faces. Covers that went wrong were measured
    // at 25 to 53 cells per triangle (thin plate: 27642 and 65297 faces for 2000) and from 220 upwards.
    const double maxUvCellsPerTriangle = 24.0;
    const double maxUvCellsSlack = 4096.0;
    // RetoPro: a cover can also be out of scale as a whole and stay under that limit. On a rough surface a sharp
    // angle of 20 to 45 degrees makes sharp edges of the bumps, and the cover then asks for many times the faces
    // that its scaling stands for [bumpy sphere, 3000 quads wanted, 30 degrees: 58488 faces; 5000 wanted: 20718
    // and 27922]. The extractor takes minutes over such a cover, most of it in cleanupTriangles, and the count
    // fit cannot use the result. What the cover asks for is its area in the plane (one cell, one quad); what the
    // scaling stands for is the island's area over the square of the quad edge. Sound covers were measured at
    // 0.59 to 1.0 times that (blob at adaptivity 1 with and without anisotropy, guided head, loose parts, and at
    // sharp angles of 30 and 60 degrees: thin plate, bracket, fins, stairs, mug), the ones of the bumpy sphere at
    // 1.96, 4.4, 20 and above 300. One came out collapsed instead, at 0.0013 (20 degrees: 15 faces for 11386).
    const double maxCoverFacesRatio = 1.6, minCoverFacesRatio = 0.25;
    const double coverFacesSlack = 64.0; // a small island is not judged by a ratio

    // The area of the cover in the plane: the number of quads that it asks for. Infinite when a value is not finite.
    double uvArea(const std::vector<std::vector<Vector2>>& triangleUvs)
    {
        double area = 0.0;
        for (const auto& uvs : triangleUvs) {
            if (uvs.size() != 3)
                continue;
            const double twice = (uvs[1][0] - uvs[0][0]) * (uvs[2][1] - uvs[0][1]) - (uvs[2][0] - uvs[0][0]) * (uvs[1][1] - uvs[0][1]);
            if (!std::isfinite(twice))
                return std::numeric_limits<double>::infinity();
            area += 0.5 * std::fabs(twice);
        }
        return area;
    }

    // The number of unit cells that the UV boxes of all triangles touch; infinite when a value is not finite.
    double uvGridCells(const std::vector<std::vector<Vector2>>& triangleUvs)
    {
        double cells = 0.0;
        for (const auto& uvs : triangleUvs) {
            if (uvs.empty())
                continue;
            double low[2] = { DBL_MAX, DBL_MAX }, high[2] = { -DBL_MAX, -DBL_MAX };
            for (const auto& uv : uvs) {
                for (size_t k = 0; k < 2; ++k) {
                    if (!std::isfinite(uv[k]) || std::fabs(uv[k]) > 1e9)
                        return std::numeric_limits<double>::infinity();
                    low[k] = std::min(low[k], uv[k]);
                    high[k] = std::max(high[k], uv[k]);
                }
            }
            cells += (std::floor(high[0]) - std::floor(low[0]) + 1.0) * (std::floor(high[1]) - std::floor(low[1]) + 1.0);
        }
        return cells;
    }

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

void AutoRemesher::prepareResample(std::vector<Vector3>& vertices,
    std::vector<std::vector<size_t>>& triangles,
    double voxelSize,
    double adaptivity,
    double sharpEdgeDegrees,
    size_t islandIndex,
    DecimationStats* decimationStats,
    std::atomic<long long>* adaptiveFieldTimeUs,
    std::vector<double>* vertexTargetLengthsOut,
    std::vector<Vector3>* decimatedVerticesOut,
    std::vector<std::vector<size_t>>* decimatedTrianglesOut)
{
    std::vector<double>& vertexTargetLengths = *vertexTargetLengthsOut;
    vertexTargetLengths.clear();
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
}

void AutoRemesher::resample(std::vector<Vector3>& vertices,
    std::vector<std::vector<size_t>>& triangles,
    double voxelSize,
    const std::vector<double>& vertexTargetLengths,
    double sharpEdgeDegrees,
    double smoothNormalDegrees,
    size_t islandIndex,
    const ProgressHandler* progressHandler)
{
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
    isotropicRemesher.setSmoothNormalDegrees(smoothNormalDegrees);
    isotropicRemesher.remesh();
    vertices = isotropicRemesher.remeshedVertices();
    triangles = isotropicRemesher.remeshedTriangles();
#if AUTO_REMESHER_DEBUG
    std::cerr << "Island[" << islandIndex << "]: Uniformly remesh done, vertex count: " << vertices.size() << " triangle count: " << triangles.size() << std::endl;
#else
    (void)islandIndex;
#endif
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

void AutoRemesher::beginProgressPhase()
{
    std::lock_guard<std::mutex> lock(m_progressMutex);
    size_t total = 0;
    for (const auto& island : m_islands)
        total += island.triangles.size();
    m_threadProgressWeights.assign(m_islands.size(), 1.0f);
    for (size_t i = 0; i < m_islands.size(); ++i) {
        if (total > 0)
            m_threadProgressWeights[i] = (float)((double)m_islands[i].triangles.size() / total);
    }
    m_threadProgress.assign(m_islands.size(), 0.0f);
    m_threadStatus.assign(m_islands.size(), nullptr);
    m_progressSum = 0.0;
    m_reportedPermille = -1;
    m_reportedStatus = nullptr;
}

namespace {

    // Area-weighted vertex normals, not normalised.
    std::vector<Vector3> accumulateVertexNormals(const std::vector<Vector3>& vertices,
        const std::vector<std::vector<size_t>>& triangles)
    {
        std::vector<Vector3> normals(vertices.size());
        for (const auto& triangle : triangles) {
            const Vector3 weighted = Vector3::crossProduct(vertices[triangle[1]] - vertices[triangle[0]],
                vertices[triangle[2]] - vertices[triangle[0]]);
            for (size_t k = 0; k < 3; ++k)
                normals[triangle[k]] += weighted;
        }
        return normals;
    }

}

// Density strokes, first place: the target lengths of the isotropic remesher.  One factor for all islands keeps
// the triangle budget: with a factor per island, paint that covers a whole island would be cancelled by its own
// normalisation (ARCHITECTURE section 10.4).
void AutoRemesher::applyPaintedSizeToTargetLengths()
{
    const SizeField field(m_guideStrokes);
    if (field.empty())
        return;
    std::vector<std::vector<double>> multipliers(m_islands.size());
    std::vector<double> densityBefore(m_islands.size(), 0.0), densityAfter(m_islands.size(), 0.0);
    tbb::parallel_for(tbb::blocked_range<size_t>(0, m_islands.size()),
        [&](const tbb::blocked_range<size_t>& range) {
            for (size_t i = range.begin(); i != range.end(); ++i) {
                const IslandContext& island = m_islands[i];
                const std::vector<Vector3> normals = accumulateVertexNormals(island.vertices, island.triangles);
                std::vector<double>& multiplier = multipliers[i];
                multiplier.resize(island.vertices.size());
                tbb::parallel_for(tbb::blocked_range<size_t>(0, multiplier.size()),
                    [&](const tbb::blocked_range<size_t>& vertexRange) {
                        for (size_t v = vertexRange.begin(); v != vertexRange.end(); ++v)
                            multiplier[v] = std::exp(field.logSize(island.vertices[v], normals[v].normalized()));
                    });
                const bool hasLengths = island.targetLengths.size() == island.vertices.size();
                for (const auto& triangle : island.triangles) {
                    const double area = Vector3::area(island.vertices[triangle[0]], island.vertices[triangle[1]], island.vertices[triangle[2]]);
                    double before = 0.0, after = 0.0;
                    for (size_t k = 0; k < 3; ++k) {
                        const double length = hasLengths ? island.targetLengths[triangle[k]] : m_voxelSize;
                        before += length / 3.0;
                        after += length * multiplier[triangle[k]] / 3.0;
                    }
                    if (before > 0.0 && after > 0.0) {
                        densityBefore[i] += area / (before * before);
                        densityAfter[i] += area / (after * after);
                    }
                }
            }
        });
    // Summed in the order of the islands, so the result does not depend on the threads.
    double before = 0.0, after = 0.0;
    for (size_t i = 0; i < m_islands.size(); ++i) {
        before += densityBefore[i];
        after += densityAfter[i];
    }
    const double shift = before > 0.0 && after > 0.0 ? std::sqrt(after / before) : 1.0;
    tbb::parallel_for(tbb::blocked_range<size_t>(0, m_islands.size()),
        [&](const tbb::blocked_range<size_t>& range) {
            for (size_t i = range.begin(); i != range.end(); ++i) {
                IslandContext& island = m_islands[i];
                if (island.targetLengths.size() != island.vertices.size())
                    island.targetLengths.assign(island.vertices.size(), m_voxelSize);
                for (size_t v = 0; v < island.targetLengths.size(); ++v)
                    island.targetLengths[v] *= multipliers[i][v] * shift;
            }
        });
    m_targetLengthShift = shift;
}

// Flow and Loop strokes: which island each part lies on, the edge paths of the loops and the direction that every
// face is asked to take.  All of it depends only on the working mesh, so solve() can run again without it.
void AutoRemesher::prepareGuides()
{
    std::vector<IslandMesh> meshes;
    meshes.reserve(m_islands.size());
    for (const auto& island : m_islands)
        meshes.push_back({ &island.vertices, &island.triangles });
    std::vector<std::vector<GuideCurve>> curves = assignGuideCurves(m_guideStrokes, meshes, m_workingEdgeLength);
    tbb::parallel_for(tbb::blocked_range<size_t>(0, m_islands.size()),
        [&](const tbb::blocked_range<size_t>& range) {
            for (size_t i = range.begin(); i != range.end(); ++i) {
                IslandContext& island = m_islands[i];
                island.curves = std::move(curves[i]);
                prepareIslandGuides(island.vertices, island.triangles, island.curves, &island.guides);
            }
        });
}

// Density strokes, second place: the size of the quads.  Again one factor over all islands, and one base edge
// length for all of them: the average edge of an island's own working mesh, which upstream uses, already follows
// the paint, and the paint would count twice.
void AutoRemesher::preparePaintedSize()
{
    m_sizeBaseEdgeLength = 0.0;
    const SizeField field(m_guideStrokes);
    if (field.empty())
        return;
    const size_t count = m_islands.size();
    std::vector<double> areas(count, 0.0), densities(count, 0.0), edgeSums(count, 0.0);
    std::vector<size_t> edgeCounts(count, 0);
    tbb::parallel_for(tbb::blocked_range<size_t>(0, count),
        [&](const tbb::blocked_range<size_t>& range) {
            for (size_t i = range.begin(); i != range.end(); ++i) {
                IslandContext& island = m_islands[i];
                const std::vector<Vector3> normals = accumulateVertexNormals(island.vertices, island.triangles);
                island.vertexLogSize.resize(island.vertices.size());
                island.faceSize.resize(island.triangles.size());
                tbb::parallel_for(tbb::blocked_range<size_t>(0, island.vertices.size()),
                    [&](const tbb::blocked_range<size_t>& vertexRange) {
                        for (size_t v = vertexRange.begin(); v != vertexRange.end(); ++v)
                            island.vertexLogSize[v] = field.logSize(island.vertices[v], normals[v].normalized());
                    });
                tbb::parallel_for(tbb::blocked_range<size_t>(0, island.triangles.size()),
                    [&](const tbb::blocked_range<size_t>& faceRange) {
                        for (size_t f = faceRange.begin(); f != faceRange.end(); ++f) {
                            const auto& triangle = island.triangles[f];
                            const Vector3& a = island.vertices[triangle[0]];
                            const Vector3& b = island.vertices[triangle[1]];
                            const Vector3& c = island.vertices[triangle[2]];
                            island.faceSize[f] = std::exp(field.logSize((a + b + c) / 3.0, Vector3::normal(a, b, c)));
                        }
                    });
                for (size_t f = 0; f < island.triangles.size(); ++f) {
                    const auto& triangle = island.triangles[f];
                    const double area = Vector3::area(island.vertices[triangle[0]], island.vertices[triangle[1]], island.vertices[triangle[2]]);
                    areas[i] += area;
                    densities[i] += area / (island.faceSize[f] * island.faceSize[f]);
                    for (size_t k = 0; k < 3; ++k) {
                        const size_t from = triangle[k], to = triangle[(k + 1) % 3];
                        // The edge as long as it would be without paint.
                        edgeSums[i] += (island.vertices[to] - island.vertices[from]).length()
                            / std::exp(0.5 * (island.vertexLogSize[from] + island.vertexLogSize[to]));
                        ++edgeCounts[i];
                    }
                }
            }
        });
    double area = 0.0, density = 0.0, edgeSum = 0.0;
    size_t edgeCount = 0;
    for (size_t i = 0; i < count; ++i) {
        area += areas[i];
        density += densities[i];
        edgeSum += edgeSums[i];
        edgeCount += edgeCounts[i];
    }
    if (!(area > 0.0) || !(density > 0.0) || 0 == edgeCount) {
        for (auto& island : m_islands) {
            island.faceSize.clear();
            island.vertexLogSize.clear();
        }
        return;
    }
    const double shift = std::sqrt(density / area);
    tbb::parallel_for(tbb::blocked_range<size_t>(0, count),
        [&](const tbb::blocked_range<size_t>& range) {
            for (size_t i = range.begin(); i != range.end(); ++i)
                for (double& size : m_islands[i].faceSize)
                    size *= shift;
        });
    m_sizeBaseEdgeLength = edgeSum / (double)edgeCount / m_targetLengthShift;
}

bool AutoRemesher::buildWorkingMesh()
{
    m_workingMeshReady = false;
    m_islands.clear();
    m_islandReports.clear();
    m_isotropicVertices.clear();
    m_isotropicTriangles.clear();
    m_decimatedVertices.clear();
    m_decimatedTriangles.clear();
    m_decimated = false;
    m_workingEdgeLength = 0.0;
    m_sizeBaseEdgeLength = 0.0;
    m_targetLengthShift = 1.0;
    m_errorMessage.clear();
    m_phaseReport.clear();
    {
        std::lock_guard<std::mutex> lock(m_stageTimingMutex);
        m_stageTimes.clear();
    }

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
        AUTO_REMESHER_LOG << "Invalid remesh input: " << invalidInputReason << std::endl;
        m_errorMessage = invalidInputReason;
        if (nullptr != m_progressHandler)
            m_progressHandler(m_tag, 1.0, invalidInputReason);
        return false;
    }
    auto t_start = std::chrono::high_resolution_clock::now();

    // Each label names the step that is about to run, not the one that just
    // finished, so the status line matches what the process is actually doing.
    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, 0.0f, "Computing voxel size");
    initializeVoxelSize();

    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, 0.01f, "Splitting mesh into islands");
    std::vector<std::vector<std::vector<size_t>>> trianglesIslands;
    MeshSeparator::splitToIslands(m_triangles, trianglesIslands);

    if (trianglesIslands.empty()) {
        AUTO_REMESHER_LOG << "Input mesh is empty" << std::endl;
        m_errorMessage = "input mesh is empty";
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
    m_islands.resize(trianglesIslands.size());
    tbb::parallel_for(tbb::blocked_range<size_t>(0, trianglesIslands.size()),
        [&](const tbb::blocked_range<size_t>& range) {
            for (size_t islandIndex = range.begin(); islandIndex != range.end(); ++islandIndex) {
                const auto& island = trianglesIslands[islandIndex];
                IslandContext& context = m_islands[islandIndex];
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
                context.inputTriangles = context.triangles.size();
                context.inputArea = calculateMeshArea(context.vertices, context.triangles);
            }
        });
    trianglesIslands.clear();
    beginProgressPhase();
    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, parallelPhaseBegin, "Remeshing uniformly");

    std::atomic<long long> adaptiveFieldTime(0);
    DecimationStats decimationStats;

    // upstream's resample() ran as one step per island.  It is two steps here, because the painted size needs
    // the target lengths of all islands before any of them is remeshed.
    tbb::parallel_for(tbb::blocked_range<size_t>(0, m_islands.size()),
        [&](const tbb::blocked_range<size_t>& range) {
            for (size_t i = range.begin(); i != range.end(); ++i) {
                IslandContext& island = m_islands[i];
                updateProgress(i, 0.0f, "Remeshing uniformly");
                // The copy of the decimated island that upstream kept for its preview is not made.
                prepareResample(island.vertices, island.triangles, m_voxelSize, m_adaptivity, m_sharpEdgeDegrees,
                    i, &decimationStats, &adaptiveFieldTime, &island.targetLengths, nullptr, nullptr);
            }
        });
    m_decimated = decimationStats.islandsDecimated.load() > 0;
    applyPaintedSizeToTargetLengths();
    tbb::parallel_for(tbb::blocked_range<size_t>(0, m_islands.size()),
        [&](const tbb::blocked_range<size_t>& range) {
            for (size_t i = range.begin(); i != range.end(); ++i) {
                IslandContext& island = m_islands[i];
                const ProgressHandler isotropicProgress = makeStageProgress(i, 0.0f, 1.0f, -1.0f);
                resample(island.vertices, island.triangles, m_voxelSize, island.targetLengths,
                    m_sharpEdgeDegrees, m_smoothNormalDegrees, i, &isotropicProgress);
                std::vector<double>().swap(island.targetLengths);
                island.edgeLength = calculateAverageEdgeLength(island.vertices, island.triangles);
                updateProgress(i, 1.0f);
            }
        });

    // The working mesh of all islands in one piece, for the callers that want to see it.
    size_t edgeCount = 0;
    double edgeSum = 0.0;
    for (const auto& island : m_islands) {
        const size_t vertexOffset = m_isotropicVertices.size();
        m_isotropicVertices.insert(m_isotropicVertices.end(), island.vertices.begin(), island.vertices.end());
        for (const auto& triangle : island.triangles) {
            std::vector<size_t> offsetTriangle;
            offsetTriangle.reserve(triangle.size());
            for (const size_t index : triangle)
                offsetTriangle.push_back(index + vertexOffset);
            m_isotropicTriangles.push_back(std::move(offsetTriangle));
        }
        edgeCount += 3 * island.triangles.size();
        edgeSum += island.edgeLength * (double)(3 * island.triangles.size());
    }
    m_workingEdgeLength = edgeCount > 0 ? edgeSum / (double)edgeCount : 0.0;

    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, parallelPhaseEnd, "Preparing guides");
    prepareGuides();
    preparePaintedSize();

    m_islandReports.resize(m_islands.size());
    for (size_t i = 0; i < m_islands.size(); ++i) {
        m_islandReports[i].inputTriangles = m_islands[i].inputTriangles;
        m_islandReports[i].inputArea = m_islands[i].inputArea;
        m_islandReports[i].workingTriangles = m_islands[i].triangles.size();
    }
    m_workingMeshReady = true;

    if (verboseLog()) {
        const auto microseconds = [](std::chrono::high_resolution_clock::time_point from) {
            return std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::high_resolution_clock::now() - from).count();
        };
        std::ostringstream line;
        line << "Working mesh: " << m_islands.size() << " islands, " << m_triangles.size() << " input triangles, "
             << m_isotropicTriangles.size() << " working triangles, average edge " << m_workingEdgeLength << ", "
             << (double)microseconds(t_start) / 1000.0 << " ms";
        m_phaseReport.push_back(line.str());
        line.str(std::string());
        if (m_decimated) {
            line << "Mesh simplifier: RAN on " << decimationStats.islandsDecimated.load() << " of "
                 << decimationStats.islandsConsidered.load() << " islands, "
                 << decimationStats.trianglesBefore.load() << " -> "
                 << decimationStats.trianglesAfter.load() << " triangles, "
                 << (double)decimationStats.timeUs.load() / 1000.0 << " ms";
        } else {
            line << "Mesh simplifier: SKIPPED (no island above "
                 << (long long)decimateTriggerRatio << "x target triangle count)";
        }
        m_phaseReport.push_back(line.str());
        line.str(std::string());
        line << "Adaptive target length field (accumulated): " << (double)adaptiveFieldTime.load() / 1000.0 << " ms";
        m_phaseReport.push_back(line.str());
        size_t curves = 0, hardEdges = 0, guidedFaces = 0, paintedIslands = 0;
        for (const auto& island : m_islands) {
            curves += island.curves.size();
            hardEdges += island.guides.hardEdges.size();
            for (const double magnitude : island.guides.faces.magnitude)
                guidedFaces += magnitude > 0.0;
            paintedIslands += !island.faceSize.empty();
        }
        line.str(std::string());
        line << "Guides: " << curves << " curves, " << hardEdges << " loop edges, " << guidedFaces << " guided faces, "
             << paintedIslands << " islands with painted size";
        m_phaseReport.push_back(line.str());
        for (const auto& text : m_phaseReport)
            std::cerr << text << std::endl;
    }

    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, 1.0, "Working mesh done");

    return true;
}

bool AutoRemesher::solve()
{
    m_errorMessage.clear();
    if (!m_workingMeshReady) {
        m_errorMessage = "solve() needs a working mesh";
        return false;
    }
    auto t_start = std::chrono::high_resolution_clock::now();

    // Outputs are filled from nothing on every call.
    m_remeshedVertices.clear();
    m_remeshedQuads.clear();
    m_isotropicTriangleUvs.clear();
    m_isotropicOriginalTriangleUvs.clear();
    m_isotropicSingularVertices.clear();
    m_isotropicExtractedConnections.clear();
    m_isotropicExtractedConnectionMoved.clear();
    m_phaseReport.clear();
    {
        std::lock_guard<std::mutex> lock(m_stageTimingMutex);
        m_stageTimes.clear();
    }
    beginProgressPhase();
    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, 0.0f, "Parameterizing");

    struct IslandSolve {
        std::unique_ptr<QuadExtractor> remesher;
        std::vector<std::vector<Vector2>> capturedUvs;
        std::vector<std::vector<Vector2>> capturedOriginalUvs;
        std::vector<uint8_t> capturedExtractedConnectionMoved;
        std::vector<Vector3> capturedSingularVertices;
        std::vector<size_t> capturedSingularVertexIndices;
        std::vector<std::pair<Vector3, Vector3>> capturedExtractedConnections;
        bool failed = false;
        bool sharpEdgesDropped = false;
        std::string message;
    };
    std::vector<IslandSolve> solves(m_islands.size());
    std::atomic<long long> parameterizeTimeAccumulated(0);
    std::atomic<long long> extractTimeAccumulated(0);

    const double guideStrength = std::max(0.0, std::min(1.0, m_guideStrength));
    const double rowWeight = guideRowWeight(guideStrength), coverBoost = guideCoverBoost(guideStrength);

    tbb::parallel_for(tbb::blocked_range<size_t>(0, m_islands.size()),
        [&](const tbb::blocked_range<size_t>& range) {
            for (size_t i = range.begin(); i != range.end(); ++i) {
                const IslandContext& island = m_islands[i];
                IslandSolve& thread = solves[i];

                auto t0 = std::chrono::high_resolution_clock::now();

                // With guide strength 0 the result is the one of a run without Flow and Loop strokes, so the
                // mesh without the embedded loops is solved.
                const bool guided = guideStrength > 0.0 && !island.guides.empty();
                const auto& vertices = guided && !island.guides.vertices.empty() ? island.guides.vertices : island.vertices;
                const auto& triangles = island.triangles;

                if (vertices.empty() || triangles.empty()) {
                    // Still retire the island, otherwise its share of the bar
                    // is never filled in and the total stalls short of the end.
                    thread.failed = true;
                    thread.message = "The island is too small for the working mesh";
                    updateProgress(i, 1.0f);
                    continue;
                }

                updateProgress(i, 0.0f, "Parameterizing");
                // RetoPro: sharp edges come first, but not at the price of no result. When the cover that was
                // solved with them is out of scale (see uvGridCells), the island is solved once more without
                // sharp-edge constraints; boundaries, guides and curvature still count. A cover that is out
                // of scale even then makes the island fail, so the extractor never gets one.
                std::unique_ptr<std::vector<std::vector<Vector2>>> uvs;
                bool parameterizeSucceeded = true;
                for (int attempt = 0; attempt < 2; ++attempt) {
                    const double sharpEdgeDegrees = 0 == attempt ? m_sharpEdgeDegrees : 180.0;
                    Parameterizer parameterizer(&vertices, &triangles, nullptr);
                    parameterizer.setProgressHandler(makeStageProgress(i, 0.0f, islandParameterizeEnd, 0.0f));
                    if (m_scaling > 0.0)
                        parameterizer.setScaling(m_scaling);
                    parameterizer.setGradientAdaptivity(m_adaptivity);
                    parameterizer.setAnisotropy(m_anisotropy);
                    parameterizer.setSharpEdgeDegrees(sharpEdgeDegrees);
                    if (guided)
                        parameterizer.setGuides(island.guides.faces.empty() ? nullptr : &island.guides.faces,
                            rowWeight, coverBoost, &island.guides.hardEdges);
                    if (!island.faceSize.empty())
                        parameterizer.setPaintedSize(&island.faceSize, &island.vertexLogSize, m_sizeBaseEdgeLength);
                    parameterizeSucceeded = true;
                    thread.message.clear();
                    try {
                        parameterizeSucceeded = parameterizer.parameterize();
                        if (!parameterizeSucceeded)
                            thread.message = "The parameterization failed";
                    } catch (const std::exception& e) {
                        // A pathological island must not abort the whole remesh,
                        // so report the parameterizer failure and skip its quads.
                        parameterizeSucceeded = false;
                        thread.message = std::string("The parameterization failed: ") + e.what();
                    } catch (...) {
                        parameterizeSucceeded = false;
                        thread.message = "The parameterization failed";
                    }
                    if (!parameterizeSucceeded)
                        break;
                    uvs = parameterizer.takeTriangleUvs();
                    if (uvs) {
                        const double cells = uvGridCells(*uvs);
                        AUTO_REMESHER_LOG << "Island " << (i + 1) << ": cover has " << cells << " cells on "
                                          << uvs->size() << " triangles" << std::endl;
                        // What the cover asks for against what its scaling stands for (maxCoverFacesRatio). Only
                        // the cover with sharp edges is judged this way: the one without them is the last resort.
                        bool tooMany = false;
                        if (0 == attempt && m_sharpEdgeDegrees < 180.0 && island.edgeLength > 0.0) {
                            double surface = 0.0;
                            for (const auto& triangle : triangles)
                                surface += Vector3::area(vertices[triangle[0]], vertices[triangle[1]], vertices[triangle[2]]);
                            const double scaling = m_scaling > 0.0 ? m_scaling : 1.0;
                            const double stands = surface / (scaling * scaling * island.edgeLength * island.edgeLength);
                            const double asks = uvArea(*uvs);
                            tooMany = !(asks <= maxCoverFacesRatio * stands + coverFacesSlack)
                                || asks < minCoverFacesRatio * stands - coverFacesSlack;
                            AUTO_REMESHER_LOG << "Island " << (i + 1) << ": cover asks for " << asks << " faces, its scaling stands for "
                                              << stands << std::endl;
                        }
                        if (tooMany || !(cells <= maxUvCellsPerTriangle * (double)uvs->size() + maxUvCellsSlack)) {
                            uvs.reset();
                            parameterizeSucceeded = false;
                            thread.message = "The parameterization is out of scale";
                            if (0 == attempt && m_sharpEdgeDegrees < 180.0) {
                                AUTO_REMESHER_LOG << "Island " << (i + 1) << ": " << thread.message
                                                  << " with sharp edges, solving it again without them." << std::endl;
                                updateProgress(i, 0.0f, "Parameterizing");
                                continue;
                            }
                            break;
                        }
                        // Save a copy of UVs for the [param] preview overlay
                        thread.capturedUvs = *uvs;
                        thread.capturedOriginalUvs = parameterizer.originalTriangleUvs();
                    }
                    thread.sharpEdgesDropped = 1 == attempt;
                    // Capture singular vertex positions for the [param] preview
                    thread.capturedSingularVertices = parameterizer.singularVertexPositions();
                    thread.capturedSingularVertexIndices = parameterizer.singularVertexIndices();
                    break;
                }
                if (!parameterizeSucceeded)
                    AUTO_REMESHER_LOG << "Island " << (i + 1) << ": " << thread.message << ", skipping this island." << std::endl;

                auto t1 = std::chrono::high_resolution_clock::now();
                parameterizeTimeAccumulated += std::chrono::duration_cast<std::chrono::microseconds>(t1 - t0).count();

                if (parameterizeSucceeded) {
                    updateProgress(i, islandParameterizeEnd);
                    thread.remesher = std::make_unique<QuadExtractor>(&vertices,
                        &triangles,
                        uvs.get());
                    thread.remesher->setOriginalTriangleUvs(&thread.capturedOriginalUvs);
                    thread.remesher->setSingularVertices(&thread.capturedSingularVertexIndices);
                    thread.remesher->setProgressHandler(makeStageProgress(i, islandParameterizeEnd, 1.0f, 1.0f));
                    if (guided && !island.guides.heldCurves.empty())
                        thread.remesher->setHeldCurves(&island.guides.heldCurves, &island.guides.heldTargets);
                    thread.remesher->setOpeningRules(m_keepOpenings, island.edgeLength, m_hasCutPlane ? m_cutPlane : nullptr);
                    bool extracted = false;
                    try {
                        extracted = thread.remesher->extract();
                        if (!extracted)
                            thread.message = "The quad extraction failed";
                    } catch (const std::exception& e) {
                        thread.message = std::string("The quad extraction failed: ") + e.what();
                    } catch (...) {
                        thread.message = "The quad extraction failed";
                    }
                    if (!extracted) {
                        AUTO_REMESHER_LOG << "Island " << (i + 1) << ": " << thread.message << ", skipping this island." << std::endl;
                        thread.remesher.reset();
                    } else {
                        thread.capturedExtractedConnections = thread.remesher->extractedConnections();
                        thread.capturedExtractedConnectionMoved = thread.remesher->extractedConnectionMoved();
                    }
                }
                thread.failed = nullptr == thread.remesher;
                updateProgress(i, 1.0f);
                auto t2 = std::chrono::high_resolution_clock::now();
                extractTimeAccumulated += std::chrono::duration_cast<std::chrono::microseconds>(t2 - t1).count();
            }
        });
    auto t_parallelEnd = std::chrono::high_resolution_clock::now();

    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, parallelPhaseEnd, "Merging mesh islands");

    // Merge isotropic UVs from all islands (for [param] preview)
    for (size_t i = 0; i < solves.size(); ++i) {
        auto& thread = solves[i];
        if (thread.capturedUvs.empty())
            continue;
        m_isotropicTriangleUvs.insert(m_isotropicTriangleUvs.end(),
            thread.capturedUvs.begin(), thread.capturedUvs.end());
        m_isotropicOriginalTriangleUvs.insert(m_isotropicOriginalTriangleUvs.end(),
            thread.capturedOriginalUvs.begin(), thread.capturedOriginalUvs.end());
    }

    // Merge singular vertex positions from all islands (for [param] preview)
    for (size_t i = 0; i < solves.size(); ++i) {
        auto& thread = solves[i];
        if (thread.capturedSingularVertices.empty())
            continue;
        m_isotropicSingularVertices.insert(m_isotropicSingularVertices.end(),
            thread.capturedSingularVertices.begin(), thread.capturedSingularVertices.end());
    }

    // Merge the raw quad-extraction connections for the [param] preview.
    for (const auto& thread : solves) {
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
    for (size_t i = 0; i < solves.size(); ++i) {
        auto& thread = solves[i];
        IslandReport& report = m_islandReports[i];
        report.outputFaces = 0;
        report.failed = thread.failed;
        report.message = thread.message;
        report.sharpEdgesDropped = false;
        if (nullptr == thread.remesher)
            continue;
        const auto& quads = thread.remesher->remeshedQuads();
        if (quads.empty()) {
            report.failed = true;
            report.message = "The quad extraction found no faces";
            continue;
        }
        report.sharpEdgesDropped = thread.sharpEdgesDropped;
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
        report.outputFaces = quads.size();
    }

    if (verboseLog()) {
        const auto elapsedUs = [](const std::chrono::high_resolution_clock::time_point& from,
                                   const std::chrono::high_resolution_clock::time_point& to) {
            return std::chrono::duration_cast<std::chrono::microseconds>(to - from).count();
        };
        std::ostringstream line;
        // Whole milliseconds hide the per-island steps on a mesh split into many
        // small islands, so keep one decimal place.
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
        // The accumulated figures sum the islands, so on a multi-island mesh they
        // add up to more than the wall clock next to them.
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
        phase("Solve phase wall clock", elapsedUs(t_start, t_parallelEnd));
        phase("Merge islands", elapsedUs(t_parallelEnd, std::chrono::high_resolution_clock::now()));
        for (const auto& text : m_phaseReport)
            std::cerr << text << std::endl;
    }

    if (nullptr != m_progressHandler)
        m_progressHandler(m_tag, 1.0, "Done");

    return true;
}

bool AutoRemesher::remesh()
{
    return buildWorkingMesh() && solve();
}

}

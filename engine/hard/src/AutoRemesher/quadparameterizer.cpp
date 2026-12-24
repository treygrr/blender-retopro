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
#include <AutoRemesher/ConstrainedLeastSquares>
#include <AutoRemesher/EngineLog>
#include <AutoRemesher/Guides>
#include <AutoRemesher/MixedIntegerLeastSquares>
#include <AutoRemesher/QuadParameterizer>
#include <AutoRemesher/SurfaceMesh>

#include <algorithm>
#include <cmath>
#include <iostream>
#include <queue>
#include <tbb/blocked_range.h>
#include <tbb/parallel_for.h>

namespace AutoRemesher {
namespace {
    Vector3 unit(const Vector3& v, const Vector3& fallback)
    {
        return v.length() < 1e-12 ? fallback.normalized() : v.normalized();
    }

    int edgeQuarterTurn(const SurfaceMesh& mesh, size_t corner,
        const std::vector<Vector3>& field, const std::vector<Vector3>& normals)
    {
        const size_t opposite = mesh.oppositeCorner(corner);
        if (opposite == SurfaceMesh::npos)
            return 0;
        const size_t f = mesh.cornerFace(corner), g = mesh.cornerFace(opposite);
        if (f > g) {
            const int r = edgeQuarterTurn(mesh, opposite, field, normals);
            return (4 - r) % 4;
        }
        size_t v0 = mesh.cornerVertex(corner), v1 = mesh.cornerVertex(mesh.nextCorner(corner));
        if (v1 < v0)
            std::swap(v0, v1);
        const Vector3 e = unit(mesh.position(v1) - mesh.position(v0), Vector3(1, 0, 0));
        const Vector3 y0 = unit(Vector3::crossProduct(normals[f], e), Vector3(0, 1, 0));
        const Vector3 yg = unit(Vector3::crossProduct(normals[g], e), Vector3(0, 1, 0));
        const double a0 = std::atan2(Vector3::dotProduct(field[f], y0), Vector3::dotProduct(field[f], e));
        int best = 0;
        double bestError = 1e100;
        Vector3 candidate = field[g];
        for (int r = 0; r < 4; ++r) {
            const double ag = std::atan2(Vector3::dotProduct(candidate, yg), Vector3::dotProduct(candidate, e));
            double d = std::fabs(a0 - ag);
            while (d > M_PI)
                d = std::fabs(d - 2.0 * M_PI);
            if (d < bestError) {
                bestError = d;
                best = r;
            }
            candidate = Vector3::crossProduct(normals[g], candidate);
        }
        return best;
    }

    enum EdgeConstraint { ConstraintNone = 0,
        ConstraintU = 1,
        ConstraintV = 2 };
    int edgeConstraint(const SurfaceMesh& mesh, size_t c, const std::vector<Vector3>& field,
        const std::vector<Vector3>& normals, double hardEdgeDegrees, const EdgeSet* loopEdges)
    {
        // An edge of an embedded loop becomes an integer line of the cover, as a sharp edge does.
        const bool loopEdge = nullptr != loopEdges && loopEdges->contains(mesh.cornerVertex(c), mesh.cornerVertex(mesh.nextCorner(c)));
        if (!loopEdge && mesh.oppositeCorner(c) != SurfaceMesh::npos && std::fabs(mesh.normalAngle(c)) * 180.0 / M_PI < hardEdgeDegrees)
            return ConstraintNone;
        const size_t f = mesh.cornerFace(c);
        const Vector3 edge = unit(mesh.edgeVector(c), Vector3(1, 0, 0));
        const Vector3 b = unit(field[f], edge);
        const Vector3 br = unit(Vector3::crossProduct(normals[f], b), Vector3(0, 1, 0));
        const bool alongB = std::acos(std::max(-1.0, std::min(1.0, std::fabs(Vector3::dotProduct(edge, b))))) < 10.0 * M_PI / 180.0;
        const bool alongBr = std::acos(std::max(-1.0, std::min(1.0, std::fabs(Vector3::dotProduct(edge, br))))) < 10.0 * M_PI / 180.0;
        if (alongB == alongBr)
            return ConstraintNone;
        return alongB ? ConstraintV : ConstraintU;
    }

    struct CoverContext {
        const SurfaceMesh& mesh;
        const std::vector<Vector3>& field;
        const std::vector<Vector3>& normals;
        const std::vector<int>& rotation;
        const std::vector<char>& seam;
        const std::vector<signed char>& cornerConstraints;
        const std::vector<double>& scalingU;
        const std::vector<double>& scalingV;
        const std::vector<double>* faceScaling;
        double scale;
        const SolveGuides* guides;
    };

    void initializeFieldAndNormals(const SurfaceMesh& mesh, const std::vector<Vector3>* guidance,
        std::vector<Vector3>* normals, std::vector<Vector3>* field)
    {
        const bool hasGuidance = guidance && guidance->size() == mesh.faceCount();
        normals->assign(mesh.faceCount(), Vector3());
        field->resize(mesh.faceCount());
        tbb::parallel_for(tbb::blocked_range<size_t>(0, mesh.faceCount()), [&](const tbb::blocked_range<size_t>& range) {
            for (size_t faceIndex = range.begin(); faceIndex != range.end(); ++faceIndex) {
                (*normals)[faceIndex] = unit(mesh.faceNormal(faceIndex), Vector3(0, 0, 1));
                Vector3 tangentAxis(1, 0, 0);
                if (std::fabs(Vector3::dotProduct(tangentAxis, (*normals)[faceIndex])) > .8)
                    tangentAxis = Vector3(0, 1, 0);
                Vector3 fieldDirection = hasGuidance ? (*guidance)[faceIndex] : tangentAxis;
                if (!hasGuidance)
                    fieldDirection = fieldDirection - (*normals)[faceIndex] * Vector3::dotProduct(fieldDirection, (*normals)[faceIndex]);
                (*field)[faceIndex] = unit(fieldDirection, mesh.edgeVector(3 * faceIndex));
            }
        });
    }

    void smoothCrossField(const SurfaceMesh& mesh, const std::vector<Vector3>& normals,
        double hardEdgeDegrees, std::vector<Vector3>* field)
    {
        std::vector<double> alpha(2 * mesh.faceCount(), 0.0);
        std::vector<char> locked(mesh.faceCount(), 0);
        tbb::parallel_for(tbb::blocked_range<size_t>(0, mesh.faceCount()), [&](const tbb::blocked_range<size_t>& range) {
            for (size_t faceIndex = range.begin(); faceIndex != range.end(); ++faceIndex) {
                alpha[2 * faceIndex] = 1.0;
                for (size_t localCorner = 0; localCorner < 3; ++localCorner) {
                    const size_t cornerIndex = 3 * faceIndex + localCorner, oppositeCornerIndex = mesh.oppositeCorner(cornerIndex);
                    if (oppositeCornerIndex != SurfaceMesh::npos && std::fabs(mesh.normalAngle(cornerIndex)) * 180.0 / M_PI < hardEdgeDegrees)
                        continue;
                    const Vector3 edge = unit(mesh.edgeVector(cornerIndex), Vector3(1, 0, 0));
                    const Vector3 fieldDirection = (*field)[faceIndex];
                    const Vector3 perpendicular = unit(Vector3::crossProduct(normals[faceIndex], fieldDirection), Vector3(0, 1, 0));
                    const double fieldAngle = std::atan2(Vector3::dotProduct(edge, perpendicular), Vector3::dotProduct(edge, fieldDirection));
                    alpha[2 * faceIndex] = std::cos(4.0 * fieldAngle);
                    alpha[2 * faceIndex + 1] = std::sin(4.0 * fieldAngle);
                    locked[faceIndex] = 1;
                }
            }
        });
        for (int iteration = 0; iteration < 40; ++iteration) {
            std::vector<double> next = alpha;
            tbb::parallel_for(tbb::blocked_range<size_t>(0, mesh.faceCount()), [&](const tbb::blocked_range<size_t>& range) {
                for (size_t f = range.begin(); f != range.end(); ++f)
                    if (!locked[f]) {
                        double x = alpha[2 * f], y = alpha[2 * f + 1];
                        const Vector3 bf = (*field)[f];
                        const Vector3 btf = unit(Vector3::crossProduct(normals[f], bf), Vector3(0, 1, 0));
                        for (size_t l = 0; l < 3; ++l) {
                            const size_t oc = mesh.oppositeCorner(3 * f + l);
                            if (oc == SurfaceMesh::npos)
                                continue;
                            const size_t g = mesh.cornerFace(oc);
                            Vector3 bg = (*field)[g];
                            bg = unit(bg - normals[f] * Vector3::dotProduct(bg, normals[f]), bf);
                            const double d = std::atan2(Vector3::dotProduct(bg, btf), Vector3::dotProduct(bg, bf));
                            const double cs = std::cos(4.0 * d), sn = std::sin(4.0 * d);
                            x += cs * alpha[2 * g] - sn * alpha[2 * g + 1];
                            y += sn * alpha[2 * g] + cs * alpha[2 * g + 1];
                        }
                        const double length = std::hypot(x, y);
                        if (length > 1e-12) {
                            next[2 * f] = x / length;
                            next[2 * f + 1] = y / length;
                        }
                    }
            });
            alpha.swap(next);
        }
        tbb::parallel_for(tbb::blocked_range<size_t>(0, mesh.faceCount()), [&](const tbb::blocked_range<size_t>& range) {
            for (size_t faceIndex = range.begin(); faceIndex != range.end(); ++faceIndex) {
                const double fieldAngle = .25 * std::atan2(alpha[2 * faceIndex + 1], alpha[2 * faceIndex]);
                const Vector3 fieldDirection = (*field)[faceIndex];
                const Vector3 perpendicular = unit(Vector3::crossProduct(normals[faceIndex], fieldDirection), Vector3(0, 1, 0));
                (*field)[faceIndex] = unit(fieldDirection * std::cos(fieldAngle) + perpendicular * std::sin(fieldAngle), fieldDirection);
            }
        });
    }

    void brushFieldAlongSpanningTree(const SurfaceMesh& mesh, const std::vector<Vector3>& normals,
        std::vector<Vector3>* field)
    {
        std::vector<char> seen(mesh.faceCount(), 0);
        if (mesh.faceCount() != 0) {
            std::queue<size_t> q;
            q.push(0);
            seen[0] = 1;
            while (!q.empty()) {
                size_t f = q.front();
                q.pop();
                for (size_t l = 0; l < 3; ++l) {
                    size_t c = 3 * f + l, oc = mesh.oppositeCorner(c);
                    if (oc == SurfaceMesh::npos)
                        continue;
                    size_t g = mesh.cornerFace(oc);
                    if (!seen[g]) {
                        int turns = edgeQuarterTurn(mesh, c, *field, normals);
                        Vector3 brushed = (*field)[g];
                        for (int k = 0; k < turns; ++k)
                            brushed = Vector3::crossProduct(normals[g], brushed);
                        (*field)[g] = unit(brushed, mesh.edgeVector(3 * g));
                        seen[g] = 1;
                        q.push(g);
                    }
                }
            }
        }
    }

    std::vector<int> computeCornerRotations(const SurfaceMesh& mesh,
        const std::vector<Vector3>& field, const std::vector<Vector3>& normals)
    {
        const size_t corners = mesh.cornerCount();
        std::vector<int> rotation(corners, 0);
        for (size_t c = 0; c < corners; ++c) {
            const size_t oc = mesh.oppositeCorner(c);
            if (oc == SurfaceMesh::npos)
                continue;
            rotation[c] = edgeQuarterTurn(mesh, c, field, normals);
        }
        return rotation;
    }

    std::vector<signed char> computeCornerConstraints(const SurfaceMesh& mesh,
        const std::vector<Vector3>& field, const std::vector<Vector3>& normals, double hardEdgeDegrees,
        const EdgeSet* loopEdges)
    {
        const size_t corners = mesh.cornerCount();
        std::vector<signed char> cornerConstraints(corners, ConstraintNone);
        tbb::parallel_for(tbb::blocked_range<size_t>(0, corners), [&](const tbb::blocked_range<size_t>& range) {
            for (size_t c = range.begin(); c != range.end(); ++c)
                cornerConstraints[c] = static_cast<signed char>(edgeConstraint(mesh, c, field, normals, hardEdgeDegrees, loopEdges));
        });
        return cornerConstraints;
    }

    void applyDirectionalSwaps(const SurfaceMesh& mesh, const std::vector<Vector3>& fieldBeforeBrush,
        const std::vector<Vector3>& field, const std::vector<Vector3>& normals,
        std::vector<double>* scalingU, std::vector<double>* scalingV)
    {
        size_t directionalSwaps = 0;
        for (size_t f = 0; f < mesh.faceCount(); ++f) {
            const Vector3 before = unit(fieldBeforeBrush[f], field[f]);
            const Vector3 after = unit(field[f], before);
            const Vector3 perpendicular = unit(Vector3::crossProduct(normals[f], after), before);
            if (std::fabs(Vector3::dotProduct(before, after)) < std::fabs(Vector3::dotProduct(before, perpendicular)))
                std::swap((*scalingU)[f], (*scalingV)[f]), ++directionalSwaps;
        }
    }

    const double quarterTurn[4][2][2] = {
        { { 1, 0 }, { 0, 1 } },
        { { 0, 1 }, { -1, 0 } },
        { { -1, 0 }, { 0, -1 } },
        { { 0, -1 }, { 1, 0 } }
    };

    void applyCurlCorrection(const SurfaceMesh& mesh, const std::vector<Vector3>& normals,
        const std::vector<int>& rotation, const std::vector<signed char>& cornerConstraints,
        const std::vector<double>* faceScaling, double scale, double regularization,
        std::vector<double>* scalingU, std::vector<double>* scalingV,
        std::vector<Vector3>* field, const SolveGuides* guides)
    {
        const size_t faceCount = mesh.faceCount();
        const bool guided = nullptr != guides && guides->hasFlow(faceCount);
        const bool hasFaceScaling = faceScaling && faceScaling->size() == faceCount;
        std::vector<double> su(faceCount), sv(faceCount);
        std::vector<Vector3> perpendicular(faceCount);
        for (size_t f = 0; f < faceCount; ++f) {
            const double faceScale = hasFaceScaling ? std::max(1e-12, (*faceScaling)[f]) : 1.0;
            su[f] = scale * faceScale * std::max(1e-12, (*scalingU)[f]);
            sv[f] = scale * faceScale * std::max(1e-12, (*scalingV)[f]);
            perpendicular[f] = unit(Vector3::crossProduct(normals[f], (*field)[f]),
                mesh.edgeVector(3 * f));
        }

        std::vector<char> anchored(faceCount, 0);
        for (size_t c = 0; c < mesh.cornerCount(); ++c)
            if (cornerConstraints[c] != ConstraintNone)
                anchored[mesh.cornerFace(c)] = 1;

        const auto request = [&](size_t corner, size_t face, double* constant,
                                 double* turnGradient, double* alongGradient, double* acrossGradient) {
            const Vector3 e = mesh.edgeVector(corner);
            const double along = Vector3::dotProduct((*field)[face], e);
            const double across = Vector3::dotProduct(perpendicular[face], e);
            constant[0] = along / su[face];
            constant[1] = across / sv[face];
            turnGradient[0] = across / su[face];
            turnGradient[1] = -along / sv[face];
            alongGradient[0] = -along / su[face];
            alongGradient[1] = 0.0;
            acrossGradient[0] = 0.0;
            acrossGradient[1] = -across / sv[face];
        };

        ConstrainedLeastSquares system(3 * faceCount);
        size_t edgeCount = 0;
        for (size_t c = 0; c < mesh.cornerCount(); ++c) {
            const size_t oc = mesh.oppositeCorner(c);
            if (oc == SurfaceMesh::npos || oc < c)
                continue;
            const size_t f = mesh.cornerFace(c), g = mesh.cornerFace(oc);
            const int r = (rotation[c] % 4 + 4) % 4;
            double here[2], hereTurn[2], hereAlong[2], hereAcross[2];
            double across[2], acrossTurn[2], acrossAlong[2], acrossAcross[2];
            request(c, f, here, hereTurn, hereAlong, hereAcross);
            request(oc, g, across, acrossTurn, acrossAlong, acrossAcross);
            const auto turned = [&](const double* value, size_t k) {
                return quarterTurn[r][k][0] * value[0] + quarterTurn[r][k][1] * value[1];
            };
            for (size_t k = 0; k < 2; ++k) {
                const double residual = here[k] + turned(across, k);
                system.addEnergy({ { 3 * f, hereTurn[k] },
                                     { 3 * f + 1, hereAlong[k] },
                                     { 3 * f + 2, hereAcross[k] },
                                     { 3 * g, turned(acrossTurn, k) },
                                     { 3 * g + 1, turned(acrossAlong, k) },
                                     { 3 * g + 2, turned(acrossAcross, k) } },
                    -residual, 1.0);
            }
            ++edgeCount;
        }
        if (0 == edgeCount)
            return;
        for (size_t f = 0; f < faceCount; ++f) {
            if (anchored[f])
                system.addConstraint({ { 3 * f, 1.0 } }, 0.0);
            else // a face that a stroke holds is not turned away from it to remove curl
                system.addEnergy({ { 3 * f, 1.0 } }, 0.0, regularization + (guided && guides->faces->coherence[f] > 0.0 ? guides->rowWeight(f) : 0.0));
            system.addEnergy({ { 3 * f + 1, 1.0 } }, 0.0, regularization);
            system.addEnergy({ { 3 * f + 2, 1.0 } }, 0.0, regularization);
        }

        std::vector<double> correction;
        if (!system.solve(&correction) || correction.size() != 3 * faceCount)
            return;

        const double limit = .3, scaleLimit = std::log(1.5);
        for (size_t f = 0; f < faceCount; ++f) {
            const double angle = std::max(-limit, std::min(limit, correction[3 * f]));
            (*field)[f] = unit(std::cos(angle) * (*field)[f] + std::sin(angle) * perpendicular[f],
                (*field)[f]);
            (*scalingU)[f] *= std::exp(std::max(-scaleLimit, std::min(scaleLimit, correction[3 * f + 1])));
            (*scalingV)[f] *= std::exp(std::max(-scaleLimit, std::min(scaleLimit, correction[3 * f + 2])));
        }
        double areaBefore = 0.0, areaAfter = 0.0;
        for (size_t f = 0; f < faceCount; ++f) {
            const double faceScale = hasFaceScaling ? std::max(1e-12, (*faceScaling)[f]) : 1.0;
            const double area = Vector3::crossProduct(mesh.edgeVector(3 * f),
                -mesh.edgeVector(3 * f + 2))
                                    .length();
            areaBefore += area / (su[f] * sv[f]);
            su[f] = scale * faceScale * std::max(1e-12, (*scalingU)[f]);
            sv[f] = scale * faceScale * std::max(1e-12, (*scalingV)[f]);
            areaAfter += area / (su[f] * sv[f]);
        }
        if (areaBefore > 0.0 && areaAfter > 0.0) {
            const double factor = std::sqrt(areaAfter / areaBefore);
            for (size_t f = 0; f < faceCount; ++f) {
                (*scalingU)[f] *= factor;
                (*scalingV)[f] *= factor;
            }
        }
    }

    std::vector<char> computeSeam(const SurfaceMesh& mesh, const std::vector<int>& rotation)
    {
        const size_t corners = mesh.cornerCount();
        std::vector<char> insideBall(corners, 0), ballSeen(mesh.faceCount(), 0);
        if (mesh.faceCount() != 0) {
            std::queue<size_t> q;
            q.push(0);
            ballSeen[0] = 1;
            while (!q.empty()) {
                const size_t f = q.front();
                q.pop();
                for (size_t l = 0; l < 3; ++l) {
                    const size_t c = 3 * f + l, oc = mesh.oppositeCorner(c);
                    if (oc == SurfaceMesh::npos || rotation[c] != 0)
                        continue;
                    const size_t g = mesh.cornerFace(oc);
                    if (!ballSeen[g]) {
                        ballSeen[g] = 1;
                        q.push(g);
                        insideBall[c] = insideBall[oc] = 1;
                    }
                }
            }
        }
        std::vector<char> seam(corners, 0);
        for (size_t c = 0; c < corners; ++c)
            seam[c] = (mesh.oppositeCorner(c) == SurfaceMesh::npos || !insideBall[c]);
        std::vector<size_t> borderDegree(mesh.vertexCount(), 0);
        for (size_t c = 0; c < corners; ++c)
            if (seam[c])
                ++borderDegree[mesh.cornerVertex(c)];
        bool changed = true;
        while (changed) {
            changed = false;
            for (size_t c = 0; c < corners; ++c) {
                const size_t oc = mesh.oppositeCorner(c);
                if (oc == SurfaceMesh::npos || !seam[c] || rotation[c] != 0)
                    continue;
                const size_t v0 = mesh.cornerVertex(c);
                if (borderDegree[v0] != 1)
                    continue;
                const size_t v1 = mesh.cornerVertex(mesh.nextCorner(c));
                seam[c] = seam[oc] = 0;
                insideBall[c] = insideBall[oc] = 1;
                if (borderDegree[v0] > 0)
                    --borderDegree[v0];
                if (borderDegree[v1] > 0)
                    --borderDegree[v1];
                changed = true;
            }
        }
        return seam;
    }

    void addRotationConstraints(MixedIntegerLeastSquares& s, size_t ax, size_t bx, int r, double sign)
    {
        r = (r % 4 + 4) % 4;
        if (r == 0) {
            s.addConstraint(ax, 1, bx, sign);
            s.addConstraint(ax + 1, 1, bx + 1, sign);
        } else if (r == 1) {
            s.addConstraint(ax, 1, bx + 1, sign);
            s.addConstraint(ax + 1, 1, bx, -sign);
        } else if (r == 2) {
            s.addConstraint(ax, 1, bx, -sign);
            s.addConstraint(ax + 1, 1, bx + 1, -sign);
        } else {
            s.addConstraint(ax, 1, bx + 1, -sign);
            s.addConstraint(ax + 1, 1, bx, sign);
        }
    }

    // RetoPro: what the cover solve did besides its values.
    struct CoverOutcome {
        bool constraintOverflow = false; // the elimination was stopped by count; there are no values
        size_t eliminationCoefficients = 0;
        int roundings = 0; // how often the integers were rounded: 1 is upstream's single rounding
    };

    // RetoPro: the quads that a set of values holds: the area of the uvs of every face.
    double coverQuadsOf(const SurfaceMesh& mesh, const std::vector<double>& values)
    {
        double quads = 0.0;
        for (size_t f = 0; f < mesh.faceCount(); ++f) {
            const size_t c = 3 * f;
            quads += 0.5 * std::abs((values[2 * (c + 1)] - values[2 * c]) * (values[2 * (c + 2) + 1] - values[2 * c + 1])
                - (values[2 * (c + 2)] - values[2 * c]) * (values[2 * (c + 1) + 1] - values[2 * c + 1]));
        }
        return quads;
    }

    bool solveQuadCover(const CoverContext& ctx, std::vector<double>* values,
        const ProgressHandler* progressHandler, bool roundAgain, bool everyList, CoverOutcome* outcome)
    {
        const SurfaceMesh& mesh = ctx.mesh;
        const std::vector<Vector3>& field = ctx.field;
        const std::vector<Vector3>& normals = ctx.normals;
        const std::vector<int>& rotation = ctx.rotation;
        const std::vector<char>& seam = ctx.seam;
        const std::vector<signed char>& cornerConstraints = ctx.cornerConstraints;
        const std::vector<double>& activeScalingU = ctx.scalingU;
        const std::vector<double>& activeScalingV = ctx.scalingV;
        const std::vector<double>* faceScaling = ctx.faceScaling;
        const double scale = ctx.scale;
        const size_t corners = mesh.cornerCount();
        const size_t uvVariables = 2 * corners;
        const size_t variables = 2 * uvVariables;
        const bool guided = nullptr != ctx.guides && ctx.guides->hasFlow(mesh.faceCount());
        const double boost = guided ? ctx.guides->boost() : 0.0;
        const auto report = [progressHandler](float fraction, const char* name) {
            if (nullptr != progressHandler && *progressHandler)
                (*progressHandler)(fraction, name);
        };
        report(0.0f, "Building cover system");
        MixedIntegerLeastSquares s(variables);
        for (size_t t = 0; t < 2 * corners; ++t)
            s.setVariablePeriod(uvVariables + t, 2);
        double expectedQuads = 0.0;
        for (size_t f = 0; f < mesh.faceCount(); ++f) {
            const Vector3 u = field[f], v = unit(Vector3::crossProduct(normals[f], u), mesh.edgeVector(3 * f));
            const double faceScale = faceScaling && faceScaling->size() == mesh.faceCount()
                ? std::max(1e-12, (*faceScaling)[f])
                : 1.0;
            const double directionalU = std::max(1e-12, activeScalingU[f]);
            const double directionalV = std::max(1e-12, activeScalingV[f]);
            const double su = scale * faceScale * directionalU;
            const double sv = scale * faceScale * directionalV;
            expectedQuads += 0.5 * Vector3::crossProduct(mesh.edgeVector(3 * f), -mesh.edgeVector(3 * f + 2)).length() / (su * sv);
            // Near a stroke the cover follows the field more closely than elsewhere.
            const double guideFactor = guided ? 1.0 + boost * std::min(1.0, ctx.guides->faces->influence[f]) : 1.0;
            for (size_t l = 0; l < 3; ++l) {
                size_t c = 3 * f + l, n = mesh.nextCorner(c);
                Vector3 e = mesh.edgeVector(c);
                const double weight = guided ? su * sv * guideFactor : su * sv;
                s.addEnergy(2 * n, 1, 2 * c, -1, Vector3::dotProduct(u, e) / su, weight);
                s.addEnergy(2 * n + 1, 1, 2 * c + 1, -1, Vector3::dotProduct(v, e) / sv, weight);
            }
        }
        s.addConstraint(0, 1);
        s.addConstraint(1, 1);
        size_t hardCoordinateCount = 0;
        for (size_t c = 0; c < corners; ++c) {
            size_t oc = mesh.oppositeCorner(c);
            if (oc == SurfaceMesh::npos)
                continue;
            const size_t tc = uvVariables + 2 * c;
            const size_t toc = uvVariables + 2 * oc;
            int r = rotation[c];
            if (seam[c]) {
                addRotationConstraints(s, tc, toc, r, 1.0);
            } else {
                s.addConstraint(tc, 1);
                s.addConstraint(tc + 1, 1);
            }
        }
        for (size_t c = 0; c < corners; ++c) {
            const size_t oc = mesh.oppositeCorner(c);
            if (oc == SurfaceMesh::npos)
                continue;
            const size_t other = mesh.nextCorner(oc);
            const size_t tc = uvVariables + 2 * c;
            const int r = (rotation[c] % 4 + 4) % 4;
            if (r == 0) {
                s.addConstraint(2 * c, 1, 2 * other, -1, tc, -1);
                s.addConstraint(2 * c + 1, 1, 2 * other + 1, -1, tc + 1, -1);
            } else if (r == 1) {
                s.addConstraint(2 * c, 1, 2 * other + 1, -1, tc, -1);
                s.addConstraint(2 * c + 1, 1, 2 * other, 1, tc + 1, -1);
            } else if (r == 2) {
                s.addConstraint(2 * c, 1, 2 * other, 1, tc, -1);
                s.addConstraint(2 * c + 1, 1, 2 * other + 1, 1, tc + 1, -1);
            } else {
                s.addConstraint(2 * c, 1, 2 * other + 1, 1, tc, -1);
                s.addConstraint(2 * c + 1, 1, 2 * other, -1, tc + 1, -1);
            }
        }
        for (size_t vertex = 0; vertex < mesh.vertexCount(); ++vertex) {
            const auto& incident = mesh.cornersAroundVertex(vertex);
            if (incident.empty())
                continue;
            size_t start = incident.front(), c = start;
            int accumulated = 0;
            bool closed = true;
            std::vector<std::pair<size_t, int>> wheel;
            do {
                if (mesh.oppositeCorner(c) == SurfaceMesh::npos) {
                    closed = false;
                    break;
                }
                wheel.push_back({ c, accumulated });
                accumulated = (accumulated + rotation[c]) % 4;
                c = mesh.nextCorner(mesh.oppositeCorner(c));
            } while (c != start && wheel.size() <= incident.size() + 1);
            if (!closed || c != start || accumulated != 0)
                continue;
            for (int coord = 0; coord < 2; ++coord) {
                std::vector<std::pair<size_t, double>> row;
                for (const auto& item : wheel) {
                    const size_t t = uvVariables + 2 * item.first;
                    const int r = item.second;
                    if (coord == 0) {
                        if (r == 0)
                            row.push_back({ t, 1 });
                        else if (r == 1)
                            row.push_back({ t + 1, 1 });
                        else if (r == 2)
                            row.push_back({ t, -1 });
                        else
                            row.push_back({ t + 1, -1 });
                    } else {
                        if (r == 0)
                            row.push_back({ t + 1, 1 });
                        else if (r == 1)
                            row.push_back({ t, -1 });
                        else if (r == 2)
                            row.push_back({ t + 1, -1 });
                        else
                            row.push_back({ t, 1 });
                    }
                }
                s.addConstraint(row);
            }
        }
        for (size_t c = 0; c < corners; ++c) {
            const size_t n = mesh.nextCorner(c);
            const int constraint = cornerConstraints[c];
            if (constraint == ConstraintV) {
                s.setVariablePeriod(2 * c + 1, 1);
                s.setVariablePeriod(2 * n + 1, 1);
                hardCoordinateCount += 2;
                s.addConstraint(2 * c + 1, 1, 2 * n + 1, -1);
            } else if (constraint == ConstraintU) {
                s.setVariablePeriod(2 * c, 1);
                s.setVariablePeriod(2 * n, 1);
                hardCoordinateCount += 2;
                s.addConstraint(2 * c, 1, 2 * n, -1);
            }
        }
        report(0.2f, "Eliminating cover constraints");
        // RetoPro: a limit by count for the elimination. An ordinary solve ends with a coefficient for every four to
        // ten variables (the gear of tests/stress/hard_surface.py at 60 degrees: 64 318 for 253 512). A rough mesh with
        // more than half of its edges as hard edges had 10 to 23 for every variable at 500 quads, and at 5000 quads the
        // rows never stopped growing. Such a solve gives no usable cover either, so it is given up here.
        s.setCoefficientLimit(4 * variables + 65536);
        const bool eliminated = s.finalizeConstraints();
        outcome->eliminationCoefficients = s.eliminationCoefficients();
        if (!eliminated) {
            outcome->constraintOverflow = true;
            return false;
        }
        // RetoPro: upstream rounds every integer of the cover in one pass. With hard edges that are close together for
        // the size of the quads (the teeth of a gear, a thin rim) this pass puts lines that are a fraction of a quad
        // apart on whole numbers that are several apart, and the cover comes back with a multiple of the quads asked
        // for: 5912 for 1607 and 496 254 for 4091 on the gear. The count fit of the caller then never finds the
        // target, and a cover that is far off was refused and the island solved without any sharp edge. So when the
        // cover holds clearly more quads than asked for (1.3 times, and 64 on top), it is rounded again in stages
        // (the integers nearest to a whole number first, a solve between the stages), with one list of stages after
        // the other until a rounding comes within a tenth of the count asked for. The rounding that comes nearest
        // to that count is kept. A cover that is not too large is upstream's, value for value. Not when more than
        // half of the inner edges are hard edges (`roundAgain` is false): those are noise, a cover that is too large
        // is the sign of it, and the caller refuses that cover and solves without sharp edges (the blob at 2.6
        // degrees: rounded again it had 1.4 times the quads, was kept, and the count fit ended 25% off).
        // Which list comes near is not to be foreseen, and a finer list is not a better one: what a list gives jumps
        // from one scaling to the next (the gear at 4000 quads, the first two solves of the count fit, in multiples
        // of the count asked for: 3.6, 5.8, 5.6, 4.0, 6.0, 0.86, 11.6, 11.7 with the one pass and the seven lists
        // below, then 26.2, 27.7, 2.0, 27.0, 1.6, 1.2, 1.0). So the lists are tickets in a lottery, and this is no
        // cure of the rounding itself. With two lists, and the second tried only when the first left twice the quads, the gear ended 15%
        // and 18% under the count at 3000 and 4000 quads and 69% over it at 5000. Each stage is one more solve,
        // which is cheap since the normal matrix is no longer multiplied out by Eigen (ConstrainedLeastSquares).
        // Every list only where the hard edges are few (`everyList`: the edges of a part). On a rough surface, where
        // more than three of ten inner edges are hard, they are grain, and the rounding that comes nearest to the
        // count is no better cover there: an icosphere with 1% of noise at a sharp angle of 30 degrees and 5000
        // quads got 83 boundary edges from it, and none with the two lists of before (the second only when the
        // first leaves twice the quads), which is what such a surface still gets.
        static const std::vector<double> roundingStages[] = {
            {},
            { 0.05, 0.15, 0.3 },
            { 0.02, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4 },
            { 0.1, 0.25 },
            { 0.03, 0.08, 0.2, 0.35 },
            { 0.01, 0.03, 0.06, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.45 },
            { 0.005, 0.01, 0.015, 0.02, 0.03, 0.04, 0.05, 0.06, 0.08, 0.1, 0.12, 0.14, 0.16, 0.18, 0.2, 0.22, 0.24, 0.26,
                0.28, 0.3, 0.32, 0.34, 0.36, 0.38, 0.4, 0.42, 0.44, 0.46, 0.48 },
            { 0.002, 0.004, 0.006, 0.008, 0.01, 0.0125, 0.015, 0.0175, 0.02, 0.025, 0.03, 0.035, 0.04, 0.045, 0.05, 0.055,
                0.06, 0.07, 0.08, 0.09, 0.1, 0.11, 0.12, 0.13, 0.14, 0.15, 0.16, 0.17, 0.18, 0.19, 0.2, 0.21, 0.22, 0.23,
                0.24, 0.25, 0.26, 0.27, 0.28, 0.29, 0.3, 0.31, 0.32, 0.33, 0.34, 0.35, 0.36, 0.37, 0.38, 0.39, 0.4, 0.41,
                0.42, 0.43, 0.44, 0.45, 0.46, 0.47, 0.48, 0.49 },
        };
        const double nearEnough = std::log(1.1);
        const size_t maximumIterations = 100;
        const size_t expectedIterations = 4;
        std::vector<double> candidate;
        double bestMiss = 0.0;
        bool any = false;
        size_t lists = 0;
        for (const std::vector<double>& stages : roundingStages) {
            if (any)
                s.restartRounding(stages);
            bool solved = true;
            // Rounding usually converges after a couple of passes, well short of the
            // cap, so spread the fraction over the passes it is expected to take and
            // clamp instead of pacing it against the cap and barely moving.
            for (size_t iteration = 0; iteration < maximumIterations; ++iteration) {
                report(0.3f + 0.65f * std::min(1.0f, (float)iteration / expectedIterations),
                    "Rounding cover to integers");
                if (!s.solveIteration()) {
                    solved = false;
                    break;
                }
                if (s.converged())
                    break;
            }
            if (!solved || !s.converged()) {
                if (!any)
                    return false; // as upstream: the first rounding decides whether there is a cover at all
                break;
            }
            ++outcome->roundings;
            candidate.resize(variables);
            for (size_t i = 0; i < variables; ++i)
                candidate[i] = s.value(i);
            const double quads = coverQuadsOf(mesh, candidate);
            const bool finite = std::isfinite(quads) && std::isfinite(expectedQuads) && expectedQuads > 0.0;
            const double miss = finite && quads > 0.0 ? std::fabs(std::log(quads / expectedQuads)) : 1e300;
            if (!any || miss < bestMiss) {
                bestMiss = miss;
                values->swap(candidate);
            }
            const bool first = !any;
            any = true;
            ++lists;
            if (!roundAgain || !finite)
                break;
            if (first) {
                if (quads <= 1.3 * expectedQuads + 64.0)
                    break;
            } else if (everyList ? bestMiss <= nearEnough : (lists >= 3 || quads <= 2.0 * expectedQuads + 64.0)) {
                break;
            }
        }
        report(0.98f, "Rounding cover to integers");
        return true;
    }

    void buildResultUv(const SurfaceMesh& mesh, const std::vector<int>& rotation,
        const std::vector<double>& allValues,
        size_t uvVariables, QuadParameterizer::Result* result)
    {
        std::vector<double> uv(allValues.begin(), allValues.begin() + uvVariables);
        for (double& coordinate : uv) {
            const double integer = std::round(coordinate);
            if (std::fabs(coordinate - integer) < 0.01)
                coordinate = integer;
        }
        result->singularVertices.clear();
        for (size_t vertex = 0; vertex < mesh.vertexCount(); ++vertex) {
            const auto& fan = mesh.cornersAroundVertex(vertex);
            int sum = 0;
            bool boundary = false;
            for (size_t c : fan) {
                sum = (sum + rotation[c]) % 4;
                if (mesh.oppositeCorner(c) == SurfaceMesh::npos)
                    boundary = true;
            }
            if (!boundary && sum != 0)
                result->singularVertices.push_back(vertex);
        }
        result->triangleUvs.assign(mesh.faceCount(), std::vector<Vector2>(3));
        for (size_t f = 0; f < mesh.faceCount(); ++f)
            for (size_t l = 0; l < 3; ++l) {
                size_t c = 3 * f + l;
                result->triangleUvs[f][l] = Vector2(uv[2 * c], uv[2 * c + 1]);
            }
    }

}

bool QuadParameterizer::parameterize(const std::vector<Vector3>& vertices,
    const std::vector<std::vector<size_t>>& triangles,
    const std::vector<Vector3>* guidance, double scaling,
    double hardEdgeDegrees, Result* result,
    const std::vector<double>* faceScaling,
    const std::vector<double>* faceScalingU,
    const std::vector<double>* faceScalingV,
    const ProgressHandler* progressHandler,
    const SolveGuides* guides)
{
    const auto report = [progressHandler](float fraction, const char* name) {
        if (nullptr != progressHandler && *progressHandler)
            (*progressHandler)(fraction, name);
    };

    if (vertices.empty() || triangles.empty() || scaling <= 0.0)
        return false;
    report(0.0f, "Initializing cover field");
    SurfaceMesh mesh(vertices, triangles);
    if (mesh.faceCount() != triangles.size())
        return false;
    const size_t corners = mesh.cornerCount();
    const size_t uvVariables = 2 * corners;
    // With a base edge the size of the quads does not follow the working mesh, which paint and small loops refine.
    const double scale = nullptr != guides && guides->baseEdge > 0.0
        ? std::max(1e-12, scaling * guides->baseEdge)
        : std::max(1e-12, scaling * mesh.averageEdgeLength());
    const EdgeSet* loopEdges = nullptr != guides && guides->hasLoops() ? guides->loopEdges : nullptr;

    std::vector<Vector3> normals;
    initializeFieldAndNormals(mesh, guidance, &normals, &result->field);
    const std::vector<Vector3> fieldBeforeBrush = result->field;

    std::vector<double> activeScalingU(mesh.faceCount(), 1.0), activeScalingV(mesh.faceCount(), 1.0);
    const bool trackDirectionalScale = faceScalingU && faceScalingV
        && faceScalingU->size() == mesh.faceCount() && faceScalingV->size() == mesh.faceCount();
    if (trackDirectionalScale) {
        activeScalingU = *faceScalingU;
        activeScalingV = *faceScalingV;
    }

    report(0.04f, "Smoothing cross field");
    if (!(guidance && guidance->size() == mesh.faceCount()))
        smoothCrossField(mesh, normals, hardEdgeDegrees, &result->field);
    brushFieldAlongSpanningTree(mesh, normals, &result->field);

    report(0.14f, "Computing corner rotations");
    const std::vector<int> rotation = computeCornerRotations(mesh, result->field, normals);
    result->cornerRotations = rotation;
    const std::vector<signed char> cornerConstraints = computeCornerConstraints(mesh, result->field,
        normals, hardEdgeDegrees, loopEdges);
    if (trackDirectionalScale)
        applyDirectionalSwaps(mesh, fieldBeforeBrush, result->field, normals,
            &activeScalingU, &activeScalingV);
    report(0.20f, "Correcting field curl");
    applyCurlCorrection(mesh, normals, rotation, cornerConstraints,
        faceScaling, scale, 1e-4, &activeScalingU, &activeScalingV, &result->field, guides);
    const std::vector<char> seam = computeSeam(mesh, rotation);

    const CoverContext ctx { mesh, result->field, normals, rotation, seam, cornerConstraints,
        activeScalingU, activeScalingV, faceScaling, scale, guides };

    // The cover solve reports on its own 0..1, so remap it into the tail of this
    // function's range and keep the fractions monotonic end to end.
    ProgressHandler coverProgress;
    if (nullptr != progressHandler && *progressHandler) {
        coverProgress = [progressHandler](float fraction, const char* name) {
            (*progressHandler)(0.35f + 0.63f * fraction, name);
        };
    }
    size_t innerCorners = 0, hardCorners = 0;
    for (size_t c = 0; c < mesh.cornerCount(); ++c) {
        if (mesh.oppositeCorner(c) == SurfaceMesh::npos)
            continue;
        ++innerCorners;
        if (!(std::fabs(mesh.normalAngle(c)) * 180.0 / M_PI < hardEdgeDegrees))
            ++hardCorners;
    }
    result->hardEdgeShare = 0 == innerCorners ? 0.0 : (double)hardCorners / (double)innerCorners;
    // The edges of a part are few, the grain of a rough surface is many (see roundingStages). Measured shares of the
    // working mesh: fins 0.03, gear 0.07 to 0.16 (8000 to 500 quads), stairs 0.10, plate with studs 0.13, loose
    // boxes 0.26; icosphere with 1% of noise at 30 degrees 0.35 and 0.54. The limit is the one that
    // collectFeatureCurves() and the corners of Parameterizer have for a rough surface.
    const double kFewHardEdges = 0.3;
    if (verboseLog())
        std::cerr << "Hard edges: " << result->hardEdgeShare << " of the inner edges" << std::endl;
    std::vector<double> allValues;
    CoverOutcome outcome;
    const bool covered = solveQuadCover(ctx, &allValues, coverProgress ? &coverProgress : nullptr,
        result->hardEdgeShare <= 0.5, result->hardEdgeShare <= kFewHardEdges, &outcome);
    result->constraintOverflow = outcome.constraintOverflow;
    result->eliminationCoefficients = outcome.eliminationCoefficients;
    result->roundings = outcome.roundings;
    if (!covered)
        return false;

    report(0.99f, "Building cover uvs");
    buildResultUv(mesh, rotation, allValues, uvVariables, result);

    // RetoPro: what the solve was asked for and what it gave, in quads.
    result->expectedQuads = 0.0;
    result->coverQuads = 0.0;
    for (size_t f = 0; f < mesh.faceCount(); ++f) {
        const double faceScale = faceScaling && faceScaling->size() == mesh.faceCount()
            ? std::max(1e-12, (*faceScaling)[f]) : 1.0;
        const double area = 0.5 * Vector3::crossProduct(mesh.edgeVector(3 * f), -mesh.edgeVector(3 * f + 2)).length();
        const double su = scale * faceScale * std::max(1e-12, activeScalingU[f]);
        const double sv = scale * faceScale * std::max(1e-12, activeScalingV[f]);
        result->expectedQuads += area / (su * sv);
        const auto& uv = result->triangleUvs[f];
        if (uv.size() < 3)
            continue;
        result->coverQuads += 0.5 * std::abs((uv[1].x() - uv[0].x()) * (uv[2].y() - uv[0].y())
            - (uv[2].x() - uv[0].x()) * (uv[1].y() - uv[0].y()));
    }
    if (!std::isfinite(result->expectedQuads))
        result->expectedQuads = -1.0;
    if (!std::isfinite(result->coverQuads))
        result->coverQuads = -1.0;
    return true;
}
}

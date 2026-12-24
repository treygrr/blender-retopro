#include <AutoRemesher/Guides>
#include <AutoRemesher/SurfaceMesh>
#include <algorithm>
#include <cmath>
#include <iostream>
#include <queue>
namespace AutoRemesher {
std::map<std::string, std::vector<Vector3>>* debugFields = nullptr;
bool settingsSmooth = true;
namespace {
    // Ericson, Real-Time Collision Detection 5.1.5, also returning barycentric weights.
    Vector3 closestOnTriangle(const Vector3& p, const Vector3& a, const Vector3& b, const Vector3& c, double* w)
    {
        const auto dot = [](const Vector3& x, const Vector3& y) { return Vector3::dotProduct(x, y); };
        const auto out = [&](double x, double y, double z) { w[0] = x; w[1] = y; w[2] = z; return a * x + b * y + c * z; };
        const Vector3 ab = b - a, ac = c - a, ap = p - a, bp = p - b, cp = p - c;
        const double d1 = dot(ab, ap), d2 = dot(ac, ap), d3 = dot(ab, bp), d4 = dot(ac, bp), d5 = dot(ab, cp), d6 = dot(ac, cp);
        if (d1 <= 0 && d2 <= 0) return out(1, 0, 0);
        if (d3 >= 0 && d4 <= d3) return out(0, 1, 0);
        const double vc = d1 * d4 - d3 * d2;
        if (vc <= 0 && d1 >= 0 && d3 <= 0) return out(1 - d1 / (d1 - d3), d1 / (d1 - d3), 0);
        if (d6 >= 0 && d5 <= d6) return out(0, 0, 1);
        const double vb = d5 * d2 - d1 * d6;
        if (vb <= 0 && d2 >= 0 && d6 <= 0) return out(1 - d2 / (d2 - d6), 0, d2 / (d2 - d6));
        const double va = d3 * d6 - d5 * d4, k = (d4 - d3) + (d5 - d6);
        if (va <= 0 && (d4 - d3) >= 0 && (d5 - d6) >= 0) return out(0, 1 - (d4 - d3) / k, (d4 - d3) / k);
        const double s = 1.0 / (va + vb + vc);
        return out(1 - vb * s - vc * s, vb * s, vc * s);
    }

    size_t nearestFace(const SurfaceMesh& m, const Vector3& p, double* w)
    {
        size_t best = 0;
        double bestDistance = 1e300;
        for (size_t f = 0; f < m.faceCount(); ++f) {
            double t[3];
            const auto& tri = m.triangle(f);
            const double d = (closestOnTriangle(p, m.position(tri[0]), m.position(tri[1]), m.position(tri[2]), t) - p).lengthSquared();
            if (d < bestDistance) {
                bestDistance = d;
                best = f;
                std::copy(t, t + 3, w);
            }
        }
        return best;
    }

    void resampleStroke(const GuideStroke& s, double spacing, long window, std::vector<Vector3>* P, std::vector<Vector3>* T);

    // Pen jitter is far below the quad size but dominates the tangent, so low-pass the
    // stroke (default sigma ~ 1 quad edge): resample at h/4, binomial filter, repeat.
    GuideStroke denoise(const GuideStroke& s, double h, int rounds = 2, int passes = 16)
    {
        GuideStroke out = s;
        for (int round = 0; round < rounds; ++round) {
            std::vector<Vector3> P, T;
            resampleStroke(out, .25 * h, 1, &P, &T);
            const long N = (long)P.size();
            if (N < 5)
                return out;
            for (int k = 0; k < passes; ++k) {
                std::vector<Vector3> next = P;
                for (long i = 0; i < N; ++i) {
                    if (!s.closed && (i == 0 || i == N - 1))
                        continue;
                    next[i] = P[i] * .5 + (P[(i + N - 1) % N] + P[(i + 1) % N]) * .25;
                }
                P.swap(next);
            }
            out.points = P;
        }
        return out;
    }

    // Uniform resampling; the tangent is a central difference over +-window samples.
    void resampleStroke(const GuideStroke& s, double spacing, long window, std::vector<Vector3>* P, std::vector<Vector3>* T)
    {
        std::vector<Vector3> in = s.points;
        if (s.closed && !in.empty())
            in.push_back(in.front());
        P->clear();
        T->clear();
        if (in.size() < 2)
            return;
        double total = 0;
        for (size_t i = 0; i + 1 < in.size(); ++i)
            total += (in[i + 1] - in[i]).length();
        const size_t n = std::max<size_t>(2, (size_t)std::ceil(total / spacing)), count = s.closed ? n : n + 1;
        double walked = 0;
        size_t seg = 0;
        for (size_t k = 0; k < count; ++k) {
            const double at = total * k / n;
            while (seg + 2 < in.size() && walked + (in[seg + 1] - in[seg]).length() < at) {
                walked += (in[seg + 1] - in[seg]).length();
                ++seg;
            }
            const double L = (in[seg + 1] - in[seg]).length(), t = L > 0 ? std::min(1.0, (at - walked) / L) : 0.0;
            P->push_back(in[seg] * (1 - t) + in[seg + 1] * t);
        }
        const long N = (long)P->size();
        for (long i = 0; i < N; ++i) {
            long a = i - window, b = i + window;
            if (s.closed) {
                a = ((a % N) + N) % N;
                b = b % N;
            } else {
                a = std::max(0l, a);
                b = std::min(N - 1, b);
            }
            T->push_back(((*P)[b] - (*P)[a]).normalized());
        }
    }
}

void projectGuides(const SurfaceMesh& mesh, const std::vector<GuideStroke>& strokes, const GuideSettings& settings, FaceGuides* out)
{
    const size_t F = mesh.faceCount();
    const double h = mesh.averageEdgeLength();
    out->direction.assign(F, Vector3());
    out->weight.assign(F, 0);
    out->falloff.assign(F, 0);
    out->hard.assign(F, 0);
    std::vector<double> sx(F, 0), sy(F, 0); // 4-RoSy accumulators in the face's first-edge basis
    for (const GuideStroke& s : strokes) {
        std::vector<Vector3> P, T;
        resampleStroke(settingsSmooth ? denoise(s, h) : s, .5 * h, 1, &P, &T);
        if (P.empty())
            continue;
        const double radius = std::max(s.radius, h);
        std::vector<Vector3> seedNormal(P.size());
        std::queue<size_t> q;
        std::vector<char> seen(F, 0);
        for (size_t i = 0; i < P.size(); ++i) {
            double w[3];
            const size_t f = nearestFace(mesh, P[i], w);
            seedNormal[i] = mesh.faceNormal(f);
            if (!seen[f]) {
                seen[f] = 1;
                q.push(f);
            }
        }
        // Flood over face adjacency, so a stroke cannot bleed through a thin wall onto the other side.
        while (!q.empty()) {
            const size_t f = q.front();
            q.pop();
            const auto& t = mesh.triangle(f);
            const Vector3 c = (mesh.position(t[0]) + mesh.position(t[1]) + mesh.position(t[2])) / 3.0, n = mesh.faceNormal(f);
            size_t owner = 0;
            double nearest = 1e300;
            for (size_t i = 0; i < P.size(); ++i) {
                const double d = (P[i] - c).length();
                if (d < nearest) {
                    nearest = d;
                    owner = i;
                }
            }
            // Distance to the tangent line at the owner sample, except past the ends.
            const Vector3 offset = c - P[owner];
            const double along = Vector3::dotProduct(offset, T[owner]);
            const bool atEnd = !s.closed && (owner == 0 || owner + 1 == P.size());
            const double d = atEnd ? nearest : std::sqrt(std::max(0.0, offset.lengthSquared() - along * along));
            if (d > radius || Vector3::dotProduct(n, seedNormal[owner]) < 0.0)
                continue;
            const double x = d / radius, fall = (1 - x * x) * (1 - x * x);
            const Vector3 dir = T[owner] - n * Vector3::dotProduct(T[owner], n);
            if (dir.length() > .2) {
                const Vector3 e = mesh.edgeVector(3 * f).normalized(), p = Vector3::crossProduct(n, e);
                const double a = 4 * std::atan2(Vector3::dotProduct(dir, p), Vector3::dotProduct(dir, e));
                sx[f] += s.weight * fall * std::cos(a);
                sy[f] += s.weight * fall * std::sin(a);
                out->falloff[f] = std::max(out->falloff[f], fall);
                if (settings.hardFactor > 0 && d < settings.hardFactor * h)
                    out->hard[f] = 1;
            }
            for (size_t k = 3 * f; k < 3 * f + 3; ++k) {
                const size_t g = mesh.adjacentFace(k);
                if (g != SurfaceMesh::npos && !seen[g]) {
                    seen[g] = 1;
                    q.push(g);
                }
            }
        }
    }
    for (size_t f = 0; f < F; ++f) {
        // Strokes that disagree cancel in the sum, so a conflict lowers its own weight.
        const double L = std::hypot(sx[f], sy[f]);
        if (L <= 0)
            continue;
        const Vector3 n = mesh.faceNormal(f), e = mesh.edgeVector(3 * f).normalized(), p = Vector3::crossProduct(n, e);
        const double a = .25 * std::atan2(sy[f], sx[f]);
        out->direction[f] = e * std::cos(a) + p * std::sin(a);
        out->weight[f] = L;
    }
}

EdgeSet embedLoops(std::vector<Vector3>* vertices, const std::vector<std::vector<size_t>>& triangles, const std::vector<GuideStroke>& strokes)
{
    EdgeSet hard;
    std::vector<Vector3>& V = *vertices;
    std::vector<char> pinned(V.size(), 0);
    for (const GuideStroke& s : strokes) {
        if (s.kind != GuideStroke::Loop)
            continue;
        const SurfaceMesh mesh(V, triangles);
        const double h = mesh.averageEdgeLength(), band = 1.2 * h;
        std::vector<Vector3> P, T;
        // Positions get a lighter filter than tangents: the full one shrinks small loops.
        resampleStroke(settingsSmooth ? denoise(s, h, 1, 6) : s, .1 * h, 1, &P, &T);
        if (P.size() < 4)
            continue;
        std::vector<double> D(V.size(), 1e300);
        std::vector<size_t> where(V.size(), 0);
        for (size_t v = 0; v < V.size(); ++v)
            for (size_t i = 0; i < P.size(); ++i) {
                const double d = (P[i] - V[v]).length();
                if (d < D[v]) {
                    D[v] = d;
                    where[v] = i;
                }
            }
        const auto usable = [&](size_t v) { return D[v] < band && !pinned[v]; };
        const auto nearestVertex = [&](const Vector3& p) {
            size_t best = 0;
            double bestDistance = 1e300;
            for (size_t v = 0; v < V.size(); ++v)
                if (usable(v) && (V[v] - p).length() < bestDistance) {
                    bestDistance = (V[v] - p).length();
                    best = v;
                }
            return best;
        };
        // Way points every ~4 edges, joined by shortest edge paths that are pulled towards the stroke.
        std::vector<size_t> way;
        for (size_t i = 0; i < P.size(); i += 40)
            way.push_back(nearestVertex(P[i]));
        way.push_back(s.closed ? way.front() : nearestVertex(P.back()));
        std::vector<size_t> path = { way[0] };
        for (size_t k = 0; k + 1 < way.size(); ++k) {
            typedef std::pair<double, size_t> Item;
            std::map<size_t, double> cost;
            std::map<size_t, size_t> from;
            std::priority_queue<Item, std::vector<Item>, std::greater<Item>> q;
            cost[way[k]] = 0;
            q.push({ 0, way[k] });
            while (!q.empty() && q.top().second != way[k + 1]) {
                const Item x = q.top();
                q.pop();
                if (x.first > cost[x.second])
                    continue;
                for (const size_t c : mesh.cornersAroundVertex(x.second))
                    for (const size_t u : { mesh.cornerVertex(mesh.nextCorner(c)), mesh.cornerVertex(mesh.previousCorner(c)) }) {
                        if (!usable(u))
                            continue;
                        const double next = x.first + (V[u] - V[x.second]).length() * (1 + 4 * D[u] * D[u] / (h * h));
                        if (!cost.count(u) || next < cost[u]) {
                            cost[u] = next;
                            from[u] = x.second;
                            q.push({ next, u });
                        }
                    }
            }
            std::vector<size_t> part;
            for (size_t at = way[k + 1]; at != way[k]; at = from[at]) {
                if (!from.count(at)) {
                    std::cerr << "Embedded loop: gap at way point " << k << std::endl;
                    part.clear();
                    break;
                }
                part.push_back(at);
            }
            path.insert(path.end(), part.rbegin(), part.rend());
        }
        if (s.closed && path.size() > 1 && path.front() == path.back())
            path.pop_back();
        const auto adjacent = [&](size_t a, size_t b) {
            for (const size_t c : mesh.cornersAroundVertex(a))
                if (mesh.cornerVertex(mesh.nextCorner(c)) == b || mesh.cornerVertex(mesh.previousCorner(c)) == b)
                    return true;
            return false;
        };
        // A triangle with two path edges would be flattened by the snap, so cut such corners.
        for (bool changed = true; changed && path.size() > 4;) {
            changed = false;
            for (size_t i = 0; i < path.size() && !changed; ++i) {
                if (!s.closed && i + 2 >= path.size())
                    break;
                const size_t j = (i + 1) % path.size(), k = (i + 2) % path.size();
                if (path[i] == path[k]) {
                    path.erase(path.begin() + std::max(j, k));
                    path.erase(path.begin() + std::min(j, k));
                    changed = true;
                } else if (adjacent(path[i], path[k])) {
                    path.erase(path.begin() + j);
                    changed = true;
                }
            }
        }
        for (const size_t v : path) {
            V[v] = P[where[v]];
            pinned[v] = 1;
        }
        for (size_t i = 0; i + 1 < path.size() + (s.closed ? 1 : 0); ++i)
            hard.insert(edgeKey(path[i], path[(i + 1) % path.size()]));
        // Tangential relaxation of two rings around the path repairs triangles squeezed by the snap.
        std::vector<char> ring(V.size(), 0);
        for (const size_t v : path)
            ring[v] = 1;
        for (int r = 0; r < 2; ++r) {
            std::vector<char> grown = ring;
            for (size_t f = 0; f < mesh.faceCount(); ++f) {
                const auto& t = mesh.triangle(f);
                if (ring[t[0]] || ring[t[1]] || ring[t[2]])
                    grown[t[0]] = grown[t[1]] = grown[t[2]] = 1;
            }
            ring.swap(grown);
        }
        for (int iteration = 0; iteration < 6; ++iteration) {
            std::vector<Vector3> next = V;
            for (size_t v = 0; v < V.size(); ++v) {
                if (!ring[v] || pinned[v])
                    continue;
                Vector3 center, normal;
                size_t count = 0;
                bool boundary = false;
                for (const size_t c : mesh.cornersAroundVertex(v)) {
                    boundary = boundary || mesh.isBoundaryCorner(c) || mesh.isBoundaryCorner(mesh.previousCorner(c));
                    const size_t a = mesh.cornerVertex(mesh.nextCorner(c)), b = mesh.cornerVertex(mesh.previousCorner(c));
                    center += V[a];
                    ++count;
                    normal += Vector3::crossProduct(V[a] - V[v], V[b] - V[v]);
                }
                if (boundary || 0 == count)
                    continue;
                normal = normal.normalized();
                const Vector3 d = center / (double)count - V[v];
                next[v] = V[v] + (d - normal * Vector3::dotProduct(d, normal)) * .5;
            }
            V.swap(next);
        }
        std::cerr << "Embedded loop: " << path.size() << " vertices" << std::endl;
    }
    return hard;
}

std::vector<StrokeSample> traceStroke(const SurfaceMesh& mesh, const GuideStroke& s)
{
    std::vector<Vector3> P, T;
    resampleStroke(settingsSmooth ? denoise(s, mesh.averageEdgeLength()) : s, .1 * mesh.averageEdgeLength(), 5, &P, &T);
    std::vector<StrokeSample> out;
    for (size_t i = 0; i < P.size(); ++i) {
        StrokeSample x;
        x.face = nearestFace(mesh, P[i], x.b);
        x.tangent = T[i];
        out.push_back(x);
    }
    return out;
}
}

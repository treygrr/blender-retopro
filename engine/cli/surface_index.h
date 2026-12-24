// SPDX-License-Identifier: MIT
// Closest point on a set of triangles, by a box tree. Segments and points are indexed as triangles that repeat a
// corner. The answer never depends on the order in which the tree is searched: of two equally near triangles the one
// with the lower index wins.
#pragma once
#include "vecmath.h"

#include <cstdint>
#include <limits>
#include <vector>

Vec3 closestPointOnTriangle(const Vec3& p, const Vec3& a, const Vec3& b, const Vec3& c);

class SurfaceIndex {
public:
    static constexpr uint32_t kNone = 0xFFFFFFFFu;

    struct Hit {
        uint32_t triangle = kNone;
        double distance = std::numeric_limits<double>::infinity();
        Vec3 point;
        explicit operator bool() const { return kNone != triangle; }
    };

    SurfaceIndex() = default;

    // Copies what it needs, so the arguments need not outlive the index.
    SurfaceIndex(const std::vector<Vec3>& vertices, const std::vector<Tri>& triangles);

    size_t size() const { return m_triangles.size(); }

    // The nearest triangle closer than `maxDistance` for which accept(triangle) is true.
    template <class Accept>
    Hit closest(const Vec3& p, double maxDistance, Accept&& accept) const
    {
        Hit hit;
        if (m_nodes.empty())
            return hit;
        double best = maxDistance < std::numeric_limits<double>::infinity() ? maxDistance * maxDistance : maxDistance;
        uint32_t stack[64];
        size_t depth = 0;
        stack[depth++] = 0;
        while (depth > 0) {
            const Node& node = m_nodes[stack[--depth]];
            if (boxDistance(node, p) > best)
                continue;
            if (node.count > 0) {
                for (uint32_t i = node.first; i < node.first + node.count; ++i) {
                    const uint32_t triangle = m_order[i];
                    const Tri& corners = m_triangles[i];
                    const Vec3 q = closestPointOnTriangle(p, m_vertices[corners[0]], m_vertices[corners[1]], m_vertices[corners[2]]);
                    const double d = squaredLength(q - p);
                    if ((d < best || (d == best && triangle < hit.triangle)) && accept(triangle)) {
                        best = d;
                        hit.triangle = triangle;
                        hit.point = q;
                    }
                }
                continue;
            }
            // The nearer child is searched first, which shrinks `best` sooner.
            const uint32_t left = node.first, right = node.first + 1;
            const bool leftFirst = boxDistance(m_nodes[left], p) <= boxDistance(m_nodes[right], p);
            stack[depth++] = leftFirst ? right : left;
            stack[depth++] = leftFirst ? left : right;
        }
        if (hit)
            hit.distance = std::sqrt(best);
        return hit;
    }

    Hit closest(const Vec3& p, double maxDistance = std::numeric_limits<double>::infinity()) const
    {
        return closest(p, maxDistance, [](uint32_t) { return true; });
    }

private:
    struct Node {
        Vec3 low, high;
        uint32_t first = 0; // inner node: index of the left child, the right one follows; leaf: first triangle slot
        uint32_t count = 0; // 0 for an inner node
    };

    static double boxDistance(const Node& node, const Vec3& p)
    {
        double sum = 0.0;
        for (size_t i = 0; i < 3; ++i) {
            const double below = node.low[i] - p[i], above = p[i] - node.high[i];
            const double d = below > 0.0 ? below : above > 0.0 ? above : 0.0;
            sum += d * d;
        }
        return sum;
    }

    std::vector<Node> m_nodes;
    std::vector<uint32_t> m_order; // slot -> triangle index
    std::vector<Tri> m_triangles; // by slot
    std::vector<Vec3> m_vertices;
};

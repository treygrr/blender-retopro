// SPDX-License-Identifier: MIT
#include "surface_index.h"

#include <algorithm>

static Vec3 closestPointOnSegment(const Vec3& p, const Vec3& a, const Vec3& b)
{
    const Vec3 ab = b - a;
    const double size = squaredLength(ab);
    if (!(size > 0.0))
        return a;
    const double t = dot(p - a, ab) / size;
    return t <= 0.0 ? a : t >= 1.0 ? b : a + ab * t;
}

// Christer Ericson, Real-Time Collision Detection, 5.1.5. A triangle without area, which is also how segments and
// points are stored, gives the closest point of its sides: the region tests below divide rounding noise by rounding
// noise there, and a compiler that contracts a * b - c * d makes that noise different from zero.
Vec3 closestPointOnTriangle(const Vec3& p, const Vec3& a, const Vec3& b, const Vec3& c)
{
    const Vec3 ab = b - a, ac = c - a, ap = p - a;
    const double abSize = squaredLength(ab), acSize = squaredLength(ac);
    if (!(squaredLength(cross(ab, ac)) > 1e-20 * abSize * acSize)) {
        const Vec3 onAb = closestPointOnSegment(p, a, b), onAc = closestPointOnSegment(p, a, c), onBc = closestPointOnSegment(p, b, c);
        const double toAb = squaredLength(onAb - p), toAc = squaredLength(onAc - p), toBc = squaredLength(onBc - p);
        return toAb <= toAc ? (toAb <= toBc ? onAb : onBc) : (toAc <= toBc ? onAc : onBc);
    }
    const double d1 = dot(ab, ap), d2 = dot(ac, ap);
    if (d1 <= 0.0 && d2 <= 0.0)
        return a;
    const Vec3 bp = p - b;
    const double d3 = dot(ab, bp), d4 = dot(ac, bp);
    if (d3 >= 0.0 && d4 <= d3)
        return b;
    const double vc = d1 * d4 - d3 * d2;
    if (vc <= 0.0 && d1 >= 0.0 && d3 <= 0.0)
        return closestPointOnSegment(p, a, b);
    const Vec3 cp = p - c;
    const double d5 = dot(ab, cp), d6 = dot(ac, cp);
    if (d6 >= 0.0 && d5 <= d6)
        return c;
    const double vb = d5 * d2 - d1 * d6;
    if (vb <= 0.0 && d2 >= 0.0 && d6 <= 0.0)
        return closestPointOnSegment(p, a, c);
    const double va = d3 * d6 - d5 * d4;
    if (va <= 0.0 && (d4 - d3) >= 0.0 && (d5 - d6) >= 0.0)
        return closestPointOnSegment(p, b, c);
    const double sum = va + vb + vc;
    if (!(sum > 0.0)) // rounding at the rim of a thin triangle: a side is right to within it
        return closestPointOnSegment(p, b, c);
    const double scale = 1.0 / sum;
    return a + ab * (vb * scale) + ac * (vc * scale);
}

SurfaceIndex::SurfaceIndex(const std::vector<Vec3>& vertices, const std::vector<Tri>& triangles)
    : m_vertices(vertices)
{
    const size_t count = triangles.size();
    if (0 == count)
        return;
    std::vector<Vec3> centres(count);
    std::vector<Box> boxes(count);
    m_order.resize(count);
    for (size_t i = 0; i < count; ++i) {
        for (uint32_t corner : triangles[i])
            boxes[i].add(vertices[corner]);
        centres[i] = boxes[i].centre();
        m_order[i] = (uint32_t)i;
    }

    const uint32_t leafSize = 6;
    struct Range {
        uint32_t node, begin, end;
    };
    m_nodes.reserve(2 * (count / (leafSize / 2) + 1));
    m_nodes.emplace_back();
    std::vector<Range> todo { { 0, 0, (uint32_t)count } };
    while (!todo.empty()) {
        const Range range = todo.back();
        todo.pop_back();
        Box bounds, centreBounds;
        for (uint32_t i = range.begin; i < range.end; ++i) {
            const Box& box = boxes[m_order[i]];
            bounds.add(box.low);
            bounds.add(box.high);
            centreBounds.add(centres[m_order[i]]);
        }
        m_nodes[range.node].low = bounds.low;
        m_nodes[range.node].high = bounds.high;
        if (range.end - range.begin <= leafSize) {
            m_nodes[range.node].first = range.begin;
            m_nodes[range.node].count = range.end - range.begin;
            continue;
        }
        const Vec3 size = centreBounds.size();
        const size_t axis = size.x() >= size.y() && size.x() >= size.z() ? 0 : size.y() >= size.z() ? 1 : 2;
        const uint32_t middle = range.begin + (range.end - range.begin) / 2;
        // The index breaks ties, so the tree is the same on every run and with every standard library.
        std::nth_element(m_order.begin() + range.begin, m_order.begin() + middle, m_order.begin() + range.end,
            [&](uint32_t a, uint32_t b) { return centres[a][axis] != centres[b][axis] ? centres[a][axis] < centres[b][axis] : a < b; });
        const uint32_t left = (uint32_t)m_nodes.size();
        m_nodes.emplace_back();
        m_nodes.emplace_back();
        m_nodes[range.node].first = left;
        m_nodes[range.node].count = 0;
        todo.push_back({ left, range.begin, middle });
        todo.push_back({ left + 1, middle, range.end });
    }
    m_triangles.resize(count);
    for (size_t i = 0; i < count; ++i)
        m_triangles[i] = triangles[m_order[i]];
}

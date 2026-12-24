// SPDX-License-Identifier: MIT
// Vector helpers for the wrapper. Unlike the methods of the core's Vector3 they use no absolute epsilon, so they
// behave the same on a model of 1e-4 and of 1e4 units: the wrapper measures in world units.
#pragma once
#include <AutoRemesher/Vector3>
#include <array>
#include <cmath>
#include <cstdint>
#include <vector>

using Vec3 = AutoRemesher::Vector3;
using Tri = std::array<uint32_t, 3>;

inline double dot(const Vec3& a, const Vec3& b)
{
    return a.x() * b.x() + a.y() * b.y() + a.z() * b.z();
}

inline Vec3 cross(const Vec3& a, const Vec3& b)
{
    return Vec3(a.y() * b.z() - a.z() * b.y(), a.z() * b.x() - a.x() * b.z(), a.x() * b.y() - a.y() * b.x());
}

inline double squaredLength(const Vec3& v)
{
    return dot(v, v);
}

inline double length(const Vec3& v)
{
    return std::sqrt(dot(v, v));
}

inline double distance(const Vec3& a, const Vec3& b)
{
    return length(a - b);
}

// The zero vector stays zero.
inline Vec3 unit(const Vec3& v)
{
    const double size = length(v);
    return size > 0.0 && std::isfinite(size) ? v / size : Vec3();
}

inline bool isNull(const Vec3& v)
{
    return 0.0 == v.x() && 0.0 == v.y() && 0.0 == v.z();
}

// Twice the area times the unit normal.
inline Vec3 areaNormal(const Vec3& a, const Vec3& b, const Vec3& c)
{
    return cross(b - a, c - a);
}

inline double triangleArea(const Vec3& a, const Vec3& b, const Vec3& c)
{
    return 0.5 * length(areaNormal(a, b, c));
}

inline Vec3 lerp(const Vec3& a, const Vec3& b, double t)
{
    return a + (b - a) * t;
}

// Axis-aligned box that grows with the points it is given.
struct Box {
    Vec3 low { INFINITY, INFINITY, INFINITY }, high { -INFINITY, -INFINITY, -INFINITY };
    void add(const Vec3& p)
    {
        for (size_t i = 0; i < 3; ++i) {
            if (p[i] < low[i])
                low[i] = p[i];
            if (p[i] > high[i])
                high[i] = p[i];
        }
    }
    bool empty() const { return !(low.x() <= high.x()); }
    Vec3 size() const { return empty() ? Vec3() : high - low; }
    Vec3 centre() const { return (low + high) * 0.5; }
    double diagonal() const { return length(size()); }
};

// The plane n.p = d with a unit normal.
struct Plane {
    Vec3 normal { 1.0, 0.0, 0.0 };
    double offset = 0.0;
    double side(const Vec3& p) const { return dot(normal, p) - offset; }
    Vec3 project(const Vec3& p) const { return p - normal * side(p); }
    Vec3 mirror(const Vec3& p) const { return p - normal * (2.0 * side(p)); }
    Vec3 mirrorDirection(const Vec3& v) const { return v - normal * (2.0 * dot(normal, v)); }
};

// Union-find over 0 .. count-1. The smaller index is always the root, so results do not depend on the order of joins.
struct DisjointSets {
    explicit DisjointSets(size_t count)
        : parent(count)
    {
        for (size_t i = 0; i < count; ++i)
            parent[i] = (uint32_t)i;
    }
    uint32_t find(uint32_t i)
    {
        while (parent[i] != i)
            i = parent[i] = parent[parent[i]];
        return i;
    }
    bool join(uint32_t a, uint32_t b) // false when they were together already
    {
        a = find(a);
        b = find(b);
        if (a == b)
            return false;
        if (a < b)
            parent[b] = a;
        else
            parent[a] = b;
        return true;
    }
    std::vector<uint32_t> parent;
};

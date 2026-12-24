// SPDX-License-Identifier: MIT
#include "strokes.h"

#include <algorithm>
#include <cmath>

namespace strokes {

double length(const std::vector<Vec3>& points, bool closed)
{
    double total = 0.0;
    for (size_t i = 0; i + 1 < points.size(); ++i)
        total += distance(points[i], points[i + 1]);
    if (closed && points.size() > 1)
        total += distance(points.back(), points.front());
    return total;
}

std::vector<Vec3> resample(const std::vector<Vec3>& points, bool closed, double spacing)
{
    if (points.size() < 2)
        return points;
    std::vector<Vec3> line = points;
    if (closed)
        line.push_back(points.front());
    double total = 0.0;
    for (size_t i = 0; i + 1 < line.size(); ++i)
        total += distance(line[i], line[i + 1]);
    // A stroke of a million quad edges is no stroke: the limit keeps a wrong radius or edge from eating the memory.
    const double wanted = spacing > 0.0 ? std::ceil(total / spacing) : 2.0;
    const size_t steps = (size_t)std::min(1e6, std::max(2.0, wanted));
    const size_t count = closed ? steps : steps + 1;
    std::vector<Vec3> out;
    out.reserve(count);
    double walked = 0.0;
    size_t segment = 0;
    for (size_t k = 0; k < count; ++k) {
        const double at = total * (double)k / (double)steps;
        while (segment + 2 < line.size() && walked + distance(line[segment], line[segment + 1]) < at) {
            walked += distance(line[segment], line[segment + 1]);
            ++segment;
        }
        const double size = distance(line[segment], line[segment + 1]);
        const double t = size > 0.0 ? std::min(1.0, std::max(0.0, (at - walked) / size)) : 0.0;
        out.push_back(lerp(line[segment], line[segment + 1], t));
    }
    if (!closed)
        out.back() = points.back(); // exactly, whatever the rounding of the walk
    return out;
}

std::vector<Vec3> lowPass(const std::vector<Vec3>& points, bool closed, double h, int rounds, int passes)
{
    std::vector<Vec3> out = points;
    for (int round = 0; round < rounds; ++round) {
        std::vector<Vec3> line = resample(out, closed, kSampleSpacing * h);
        const size_t count = line.size();
        if (count < 5)
            return out;
        std::vector<Vec3> next(count);
        for (int pass = 0; pass < passes; ++pass) {
            for (size_t i = 0; i < count; ++i) {
                if (!closed && (0 == i || count - 1 == i))
                    next[i] = line[i];
                else
                    next[i] = line[i] * 0.5 + (line[(i + count - 1) % count] + line[(i + 1) % count]) * 0.25;
            }
            line.swap(next);
        }
        out.swap(line);
    }
    return out;
}

std::vector<Vec3> tangents(const std::vector<Vec3>& points, bool closed)
{
    const size_t count = points.size();
    std::vector<Vec3> out(count);
    for (size_t i = 0; i < count; ++i) {
        size_t before, after;
        if (closed) {
            before = (i + count - 1) % count;
            after = (i + 1) % count;
        } else {
            before = i > 0 ? i - 1 : 0;
            after = i + 1 < count ? i + 1 : count - 1;
        }
        out[i] = unit(points[after] - points[before]);
    }
    return out;
}

std::vector<double> arcParameters(const std::vector<Vec3>& points, bool closed)
{
    std::vector<double> parameters(points.size(), 0.0);
    for (size_t i = 1; i < points.size(); ++i)
        parameters[i] = parameters[i - 1] + distance(points[i - 1], points[i]);
    const double total = length(points, closed);
    if (total > 0.0) {
        for (double& u : parameters)
            u /= total;
    }
    return parameters;
}

Vec3 valueAt(const std::vector<Vec3>& values, const std::vector<double>& parameters, bool closed, double u)
{
    const size_t count = values.size();
    if (0 == count)
        return Vec3();
    if (1 == count)
        return values[0];
    // First point whose parameter is above u.
    const size_t after = (size_t)(std::upper_bound(parameters.begin(), parameters.end(), u) - parameters.begin());
    if (0 == after)
        return values[0];
    if (after < count) {
        const double span = parameters[after] - parameters[after - 1];
        return lerp(values[after - 1], values[after], span > 0.0 ? (u - parameters[after - 1]) / span : 0.0);
    }
    if (!closed)
        return values[count - 1];
    const double span = 1.0 - parameters[count - 1]; // the closing segment
    return lerp(values[count - 1], values[0], span > 0.0 ? std::min(1.0, (u - parameters[count - 1]) / span) : 0.0);
}

}

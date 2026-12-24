// SPDX-License-Identifier: MIT
#include "clean.h"
#include "events.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <string>
#include <unordered_set>
#include <utility>

namespace {

constexpr uint32_t kNone = 0xFFFFFFFFu;
constexpr double kWeldTolerance = 1e-6; // of the diagonal
// ... and never more than this share of the median edge of the file. One vertex that flew off makes the diagonal as
// large as it likes, and 1e-6 of it then welds the model itself into a lump [sphere of 20480 triangles with a stray
// triangle at x = 1e5: 19201 of them were welded away, and the report said coverage 1.0].
constexpr double kWeldEdgeShare = 0.01;
constexpr double kFlatTriangle = 1e-9; // height over longest side below which a triangle has no area
constexpr size_t kMaxFacesPerEdge = 64; // above this nothing is paired at an edge: it is no surface there

// One side of a triangle. `corner` is 3 * triangle + k for the side from corner k to corner k + 1.
struct EdgeUse {
    uint64_t key; // lower vertex << 32 | higher vertex
    uint32_t corner;
    bool operator<(const EdgeUse& other) const { return key != other.key ? key < other.key : corner < other.corner; }
};

std::vector<EdgeUse> sortedEdges(const std::vector<Tri>& triangles)
{
    std::vector<EdgeUse> edges;
    edges.reserve(3 * triangles.size());
    for (size_t t = 0; t < triangles.size(); ++t) {
        for (uint32_t k = 0; k < 3; ++k) {
            const uint32_t a = triangles[t][k], b = triangles[t][(k + 1) % 3];
            edges.push_back({ (uint64_t)std::min(a, b) << 32 | std::max(a, b), (uint32_t)(3 * t + k) });
        }
    }
    std::sort(edges.begin(), edges.end());
    return edges;
}

// Calls visit(begin, end) for every group of sides that share an edge.
template <class Visit>
void forEachEdge(const std::vector<EdgeUse>& edges, Visit&& visit)
{
    for (size_t begin = 0, end = 0; begin < edges.size(); begin = end) {
        for (end = begin + 1; end < edges.size() && edges[end].key == edges[begin].key; ++end) { }
        visit(begin, end);
    }
}

// True when the side runs from its lower to its higher vertex.
bool runsUp(const std::vector<Tri>& triangles, uint32_t corner)
{
    const Tri& tri = triangles[corner / 3];
    return tri[corner % 3] < tri[(corner % 3 + 1) % 3];
}

// Grid cell -> first vertex in it, open addressing. Only asked for single keys, so its layout never shows. A slot is
// empty by its value (kNone), never by its key: every 64-bit key is a valid one. [Before, the key ~0 was the mark of
// an empty slot, and a cell index that had overflowed could equal it: find() then took the first empty slot for a
// hit and followed a chain that was never written (SIGBUS on a mesh with one vertex at x = -1e16).]
class CellMap {
public:
    explicit CellMap(size_t expected)
    {
        size_t capacity = 16;
        while (capacity < 2 * expected)
            capacity <<= 1;
        m_keys.assign(capacity, 0);
        m_values.assign(capacity, kNone);
        m_mask = capacity - 1;
    }
    uint32_t* find(uint64_t key)
    {
        for (uint64_t i = hash(key);; i = (i + 1) & m_mask) {
            if (kNone == m_values[i])
                return nullptr;
            if (m_keys[i] == key)
                return &m_values[i];
        }
    }
    uint32_t& insert(uint64_t key, uint32_t value) // the key must be new, the value not kNone
    {
        uint64_t i = hash(key);
        while (kNone != m_values[i])
            i = (i + 1) & m_mask;
        m_keys[i] = key;
        m_values[i] = value;
        return m_values[i];
    }

private:
    uint64_t hash(uint64_t key) const
    {
        key ^= key >> 31;
        key *= 0x9E3779B97F4A7C15ull;
        key ^= key >> 29;
        return key & m_mask;
    }
    std::vector<uint64_t> m_keys;
    std::vector<uint32_t> m_values;
    uint64_t m_mask = 0;
};

// One 64-bit key from three numbers. Two cells may share a key; then they share a chain, and the distance test in
// weld() sorts their vertices out.
uint64_t mixKey(uint64_t x, uint64_t y, uint64_t z)
{
    uint64_t h = x * 0x9E3779B97F4A7C15ull;
    h = (h ^ (h >> 32) ^ y) * 0xC2B2AE3D27D4EB4Full;
    h = (h ^ (h >> 29) ^ z) * 0x165667B19E3779F9ull;
    return h ^ (h >> 32);
}

// Merges vertices that are closer than `tolerance`, in the order of their index: a vertex joins the nearest earlier
// one that is close enough. Returns the new index of every input vertex, kNone for those that no face uses.
//
// The grid starts at `origin`, a point in the bulk of the vertices (the median of each axis), and its cell numbers
// are signed. A vertex more than 2^52 cells from there lies where a cell is finer than the numbers that hold it:
// it has no cell, and joins only a vertex with exactly its own coordinates. [Before, the grid started at the corner
// of the bounding box and the cell number was cast to an unsigned 64-bit number unchecked. With the weld limit of
// 1% of the median edge, one vertex at 1e16 put every other vertex beyond 2^64 cells: on arm64 all of them fell
// into one cell (a quadratic weld that did not end on a million triangles) or onto the map's "empty" key (a crash).]
std::vector<uint32_t> weld(const TriMesh& input, const std::vector<char>& used, const Vec3& origin, double tolerance, std::vector<Vec3>* vertices)
{
    const double cell = 2.0 * tolerance;
    constexpr double kFarCells = 4503599627370496.0; // 2^52
    size_t usedCount = 0;
    for (char flag : used)
        usedCount += flag ? 1 : 0;
    CellMap cells(usedCount);
    std::vector<uint32_t> nextInCell;
    std::vector<uint32_t> newIndex(input.vertices.size(), kNone);
    vertices->clear();
    vertices->reserve(usedCount);
    nextInCell.reserve(usedCount);
    for (size_t v = 0; v < input.vertices.size(); ++v) {
        if (!used[v])
            continue;
        const Vec3& p = input.vertices[v];
        // With cells twice as wide as the tolerance, a near vertex lies in this cell or in the neighbour on the
        // side of the cell where p is: eight cells in all.
        int64_t base[3] = { 0, 0, 0 }, other[3] = { 0, 0, 0 };
        bool far = false;
        for (size_t i = 0; i < 3; ++i) {
            const double scaled = (p[i] - origin[i]) / cell;
            if (!(std::abs(scaled) < kFarCells)) { // also when it is not a number
                far = true;
                break;
            }
            const double floor = std::floor(scaled);
            base[i] = (int64_t)floor;
            other[i] = scaled - floor < 0.5 ? base[i] - 1 : base[i] + 1;
        }
        uint64_t keys[8];
        unsigned keyCount = 8;
        if (far) {
            // The key of the coordinates themselves; ~0 keeps these chains apart from those of the grid's corner.
            uint64_t bits[3];
            for (size_t i = 0; i < 3; ++i) {
                const double value = 0.0 == p[i] ? 0.0 : p[i]; // -0 and 0 are one place
                std::memcpy(&bits[i], &value, sizeof value);
            }
            keys[0] = ~mixKey(bits[0], bits[1], bits[2]);
            keyCount = 1;
        } else {
            for (unsigned corner = 0; corner < 8; ++corner)
                keys[corner] = mixKey((uint64_t)(corner & 1 ? other[0] : base[0]), (uint64_t)(corner & 2 ? other[1] : base[1]), (uint64_t)(corner & 4 ? other[2] : base[2]));
        }
        uint32_t best = kNone;
        double bestDistance = tolerance * tolerance;
        for (unsigned corner = 0; corner < keyCount; ++corner) {
            const uint32_t* head = cells.find(keys[corner]);
            for (uint32_t i = nullptr == head ? kNone : *head; kNone != i; i = nextInCell[i]) {
                const double d = squaredLength((*vertices)[i] - p);
                if (d < bestDistance || (d == bestDistance && i < best)) {
                    bestDistance = d;
                    best = i;
                }
            }
        }
        if (kNone != best) {
            newIndex[v] = best;
            continue;
        }
        const uint32_t index = (uint32_t)vertices->size();
        newIndex[v] = index;
        vertices->push_back(p);
        const uint64_t key = keys[0]; // the vertex's own cell: corner 0 takes `base` on every axis
        if (uint32_t* head = cells.find(key)) {
            nextInCell.push_back(*head);
            *head = index;
        } else {
            nextInCell.push_back(kNone);
            cells.insert(key, index);
        }
    }
    return newIndex;
}

// The median of each axis over the vertices in use: a point inside the bulk of the model, wherever strays lie.
Vec3 bulkCentre(const TriMesh& input, const std::vector<char>& used)
{
    Vec3 centre;
    std::vector<double> values;
    for (size_t axis = 0; axis < 3; ++axis) {
        values.clear();
        for (size_t v = 0; v < input.vertices.size(); ++v) {
            if (used[v])
                values.push_back(input.vertices[v][axis]);
        }
        if (values.empty())
            continue;
        const auto middle = values.begin() + (std::ptrdiff_t)(values.size() / 2);
        std::nth_element(values.begin(), middle, values.end());
        centre[axis] = *middle;
    }
    return centre;
}

struct TripleHash {
    size_t operator()(const Tri& t) const
    {
        uint64_t h = t[0] * 0x9E3779B97F4A7C15ull;
        h = (h ^ (h >> 32) ^ t[1]) * 0xC2B2AE3D27D4EB4Full;
        h = (h ^ (h >> 29) ^ t[2]) * 0x165667B19E3779F9ull;
        return (size_t)(h ^ (h >> 32));
    }
};

// Sum over the triangles of the signed volume of the tetrahedron that each spans with `origin`.
double signedVolume(const Vec3& origin, const Vec3& a, const Vec3& b, const Vec3& c)
{
    return dot(a - origin, cross(b - origin, c - origin)) / 6.0;
}

// Angle between the normals of two triangles, 0 for a flat pair and pi for a fold.
double foldAngle(const std::vector<Vec3>& vertices, const Tri& first, const Tri& second)
{
    const Vec3 n1 = unit(areaNormal(vertices[first[0]], vertices[first[1]], vertices[first[2]]));
    const Vec3 n2 = unit(areaNormal(vertices[second[0]], vertices[second[1]], vertices[second[2]]));
    return std::acos(std::min(1.0, std::max(-1.0, dot(n1, n2))));
}

void flipTriangle(Tri* tri)
{
    std::swap((*tri)[1], (*tri)[2]);
}

// A flat triangle with three different corners has one corner on its long side. Leaving it out opens a slit without
// width in a surface that was closed: the long side keeps one face, and so do the two short sides across it. The core
// takes such a slit for an opening of the mesh and can leave a hole there, and a closed input would be reported as an
// open one (a machined bracket with 114 such triangles had six "openings", and its result a hole that nobody
// announced). So the triangle across the long side is split at that corner, and the short sides get their partner
// back. `caps` holds the flat triangles that were left out, the corner on the long side first. A cap whose long
// side has two or more faces in the mesh is left as it is: there the surface is folded anyway.
//
// Caps whose long side is the long side of another cap only fill, together, a slit between two rows of sides on one
// line, with other vertices in each row (a boolean cut leaves that along a face of the cutter; the bracket of the
// stress corpus kept two such slits of 4 and 15 sides, and its result a hole without `new_openings`). Splitting
// "the triangle across" finds nothing there. The rows are made equal instead: a side with a single face that runs
// between two corners of these caps is split at every corner of them that lies on it, within `tolerance`, and then
// each piece has its partner in the other row.
void closeCapSlits(std::vector<Tri> caps, const std::vector<Vec3>& vertices, double tolerance, std::vector<Tri>* triangles)
{
    const auto keyOf = [](uint32_t a, uint32_t b) { return (uint64_t)std::min(a, b) << 32 | std::max(a, b); };
    // A split makes sides that the next cap of a chain may need, so several rounds; each must close a slit.
    for (int round = 0; round < 8 && !caps.empty(); ++round) {
        const std::vector<EdgeUse> edges = sortedEdges(*triangles);
        std::vector<char> touched(triangles->size(), 0);
        std::vector<Tri> waiting;
        bool progress = false;
        for (const Tri& cap : caps) {
            EdgeUse wanted;
            wanted.key = keyOf(cap[1], cap[2]);
            wanted.corner = 0;
            const auto first = std::lower_bound(edges.begin(), edges.end(), wanted);
            size_t uses = 0;
            for (auto it = first; it != edges.end() && it->key == wanted.key; ++it)
                ++uses;
            if (1 != uses) {
                if (0 == uses)
                    waiting.push_back(cap); // a later split may bring the side
                continue;
            }
            const uint32_t t = first->corner / 3, k = first->corner % 3;
            if (touched[t]) {
                waiting.push_back(cap);
                continue;
            }
            Tri& across = (*triangles)[t];
            const uint32_t from = across[k], to = across[(k + 1) % 3], apex = across[(k + 2) % 3];
            if (apex == cap[0])
                continue; // the same three corners: a fold, nothing to split
            touched[t] = 1;
            across = { from, cap[0], apex };
            triangles->push_back({ cap[0], to, apex });
            progress = true;
        }
        if (!progress)
            break;
        caps.swap(waiting);
    }
    if (caps.empty())
        return;

    // --- rows of sides on one line -------------------------------------------------------------------------------------
    // Caps that share a corner belong to one slit. A slit of thousands of corners is no boolean seam, and the search
    // below is quadratic in its size, so it is left alone.
    constexpr size_t kMaxSlitCorners = 4096;
    std::vector<uint32_t> corners;
    for (const Tri& cap : caps)
        corners.insert(corners.end(), cap.begin(), cap.end());
    std::sort(corners.begin(), corners.end());
    corners.erase(std::unique(corners.begin(), corners.end()), corners.end());
    const auto slotOf = [&](uint32_t vertex) { return (uint32_t)(std::lower_bound(corners.begin(), corners.end(), vertex) - corners.begin()); };
    const auto isCorner = [&](uint32_t vertex) { return std::binary_search(corners.begin(), corners.end(), vertex); };
    DisjointSets slits(corners.size());
    for (const Tri& cap : caps) {
        slits.join(slotOf(cap[0]), slotOf(cap[1]));
        slits.join(slotOf(cap[0]), slotOf(cap[2]));
    }
    std::vector<std::pair<uint32_t, uint32_t>> members(corners.size()); // slit, vertex: sorted, so a slit is a range
    for (uint32_t slot = 0; slot < corners.size(); ++slot)
        members[slot] = { slits.find(slot), corners[slot] };
    std::sort(members.begin(), members.end());
    for (int round = 0; round < 4; ++round) {
        const std::vector<EdgeUse> edges = sortedEdges(*triangles);
        std::vector<char> touched(triangles->size(), 0);
        bool progress = false;
        for (size_t begin = 0, end = 0; begin < edges.size(); begin = end) {
            for (end = begin + 1; end < edges.size() && edges[end].key == edges[begin].key; ++end) { }
            const uint32_t low = (uint32_t)(edges[begin].key >> 32), high = (uint32_t)edges[begin].key;
            if (1 != end - begin || !isCorner(low) || !isCorner(high))
                continue;
            const uint32_t slit = slits.find(slotOf(low)), t = edges[begin].corner / 3, k = edges[begin].corner % 3;
            if (slit != slits.find(slotOf(high)) || touched[t])
                continue;
            const auto first = std::lower_bound(members.begin(), members.end(), std::make_pair(slit, 0u));
            size_t size = 0;
            for (auto it = first; it != members.end() && it->first == slit; ++it)
                ++size;
            if (size > kMaxSlitCorners)
                continue;
            const Tri across = (*triangles)[t];
            const uint32_t from = across[k], to = across[(k + 1) % 3], apex = across[(k + 2) % 3];
            const Vec3 side = vertices[to] - vertices[from];
            const double squared = squaredLength(side);
            std::vector<std::pair<double, uint32_t>> inside; // share of the side, vertex
            for (auto it = first; it != first + (std::ptrdiff_t)size && squared > 0.0; ++it) {
                const uint32_t vertex = it->second;
                if (vertex == from || vertex == to || vertex == apex)
                    continue;
                const Vec3 offset = vertices[vertex] - vertices[from];
                const double at = dot(offset, side) / squared;
                if (at > 0.0 && at < 1.0 && !(squaredLength(offset - side * at) > tolerance * tolerance))
                    inside.push_back({ at, vertex });
            }
            if (inside.empty())
                continue;
            std::sort(inside.begin(), inside.end());
            touched[t] = 1;
            (*triangles)[t] = { from, inside.front().second, apex };
            for (size_t i = 1; i < inside.size(); ++i)
                triangles->push_back({ inside[i - 1].second, inside[i].second, apex });
            triangles->push_back({ inside.back().second, to, apex });
            progress = true;
        }
        if (!progress)
            break;
    }
}

}

CleanedMesh cleanMesh(const TriMesh& input, size_t targetQuads)
{
    CleanedMesh out;
    out.inputVertices = input.vertices.size();
    out.inputTriangles = input.triangles.size();
    if (input.triangles.empty())
        throw EngineError(ExitBadInput, "no_faces", "The mesh has no faces");

    // --- weld --------------------------------------------------------------------------------------------------------
    std::vector<char> used(input.vertices.size(), 0);
    Box box;
    size_t usedCount = 0;
    for (const Tri& tri : input.triangles) {
        for (uint32_t corner : tri) {
            if (!used[corner]) {
                used[corner] = 1;
                ++usedCount;
                box.add(input.vertices[corner]);
            }
        }
    }
    out.diagonal = box.diagonal();
    const EngineError noArea(ExitBadInput, "zero_area", "The mesh has no surface area");
    if (!(out.diagonal > 0.0) || !std::isfinite(out.diagonal))
        throw noArea;
    double tolerance = kWeldTolerance * out.diagonal;
    {
        std::vector<double> lengths;
        lengths.reserve(3 * input.triangles.size());
        for (const Tri& tri : input.triangles) {
            for (size_t k = 0; k < 3; ++k) {
                const double d = distance(input.vertices[tri[k]], input.vertices[tri[(k + 1) % 3]]);
                if (d > 0.0)
                    lengths.push_back(d);
            }
        }
        if (!lengths.empty()) {
            const auto middle = lengths.begin() + (std::ptrdiff_t)(lengths.size() / 2);
            std::nth_element(lengths.begin(), middle, lengths.end());
            tolerance = std::min(tolerance, kWeldEdgeShare * *middle);
        }
    }
    std::vector<Vec3> vertices;
    const std::vector<uint32_t> welded = weld(input, used, bulkCentre(input, used), tolerance, &vertices);
    out.weldedVertices = usedCount - vertices.size();

    // --- degenerate and duplicate triangles --------------------------------------------------------------------------
    std::vector<Tri> triangles;
    triangles.reserve(input.triangles.size());
    std::vector<Tri> caps; // flat, but with three different corners: the middle one comes first
    {
        std::unordered_set<Tri, TripleHash> seen; // only asked for membership
        seen.reserve(input.triangles.size());
        for (const Tri& raw : input.triangles) {
            const Tri tri { welded[raw[0]], welded[raw[1]], welded[raw[2]] };
            const Vec3 &a = vertices[tri[0]], &b = vertices[tri[1]], &c = vertices[tri[2]];
            const double sides[3] = { squaredLength(c - b), squaredLength(a - c), squaredLength(b - a) }; // opposite a, b, c
            const double longest = std::max({ sides[0], sides[1], sides[2] });
            if (tri[0] == tri[1] || tri[1] == tri[2] || tri[2] == tri[0]) {
                ++out.removedDegenerate;
                continue;
            }
            if (!(length(areaNormal(a, b, c)) > kFlatTriangle * longest)) {
                ++out.removedDegenerate;
                const uint32_t middle = sides[0] == longest ? 0 : sides[1] == longest ? 1 : 2;
                caps.push_back({ tri[middle], tri[(middle + 1) % 3], tri[(middle + 2) % 3] });
                continue;
            }
            Tri sorted = tri;
            std::sort(sorted.begin(), sorted.end());
            if (!seen.insert(sorted).second) {
                ++out.removedDuplicate;
                continue;
            }
            triangles.push_back(tri);
        }
    }
    if (triangles.empty())
        throw noArea;
    closeCapSlits(caps, vertices, tolerance, &triangles);
    const size_t count = triangles.size();

    // --- consistent winding inside every patch -----------------------------------------------------------------------
    // A patch is what hangs together through edges of exactly two faces. `flipped` remembers what was turned.
    std::vector<char> flipped(count, 0);
    std::vector<EdgeUse> edges = sortedEdges(triangles);
    {
        std::vector<uint32_t> mate(3 * count, kNone);
        std::vector<char> rim(count, 0); // triangle with a side that no other face shares
        forEachEdge(edges, [&](size_t begin, size_t end) {
            if (2 == end - begin) {
                mate[edges[begin].corner] = edges[begin + 1].corner;
                mate[edges[begin + 1].corner] = edges[begin].corner;
            } else if (1 == end - begin) {
                rim[edges[begin].corner / 3] = 1;
            } else {
                ++out.nonmanifoldEdges;
            }
        });
        std::vector<char> visited(count, 0);
        std::vector<uint32_t> stack, patch;
        bool anyFlip = false;
        for (uint32_t seed = 0; seed < count; ++seed) {
            if (visited[seed])
                continue;
            visited[seed] = 1;
            stack.assign(1, seed);
            patch.clear();
            while (!stack.empty()) {
                const uint32_t t = stack.back();
                stack.pop_back();
                patch.push_back(t);
                for (uint32_t k = 0; k < 3; ++k) {
                    const uint32_t side = 3 * t + k, other = mate[side];
                    if (kNone == other)
                        continue;
                    // Two faces agree when they run along their common edge in opposite directions.
                    const char wanted = (char)(flipped[t] ^ (runsUp(triangles, side) == runsUp(triangles, other) ? 1 : 0));
                    if (!visited[other / 3]) {
                        visited[other / 3] = 1;
                        flipped[other / 3] = wanted;
                        stack.push_back(other / 3);
                    }
                    // A face that was reached before with the other winding lies on a one-sided surface, like a
                    // Moebius band. Nothing is done here: the two then run the same way along this edge, and the
                    // pairing below separates them.
                }
            }
            // A patch without a rim encloses a volume, so "outward" has a meaning already.
            bool closed = true;
            double volume = 0.0;
            const Vec3 origin = vertices[triangles[seed][0]];
            for (uint32_t t : patch) {
                closed = closed && !rim[t];
                const Tri& tri = triangles[t];
                volume += (flipped[t] ? -1.0 : 1.0) * signedVolume(origin, vertices[tri[0]], vertices[tri[1]], vertices[tri[2]]);
            }
            for (uint32_t t : patch) {
                if (closed && volume < 0.0)
                    flipped[t] = (char)!flipped[t];
                anyFlip = anyFlip || flipped[t];
            }
        }
        if (anyFlip) {
            for (size_t t = 0; t < count; ++t) {
                if (flipped[t])
                    flipTriangle(&triangles[t]);
            }
            edges = sortedEdges(triangles);
        }
    }

    // --- which faces stay joined at each edge ------------------------------------------------------------------------
    // Two faces that run in opposite directions; where an edge has more, the flattest such pairs.
    std::vector<std::pair<uint32_t, uint32_t>> links;
    links.reserve(edges.size() / 2);
    {
        struct Pair {
            double angle;
            uint32_t first, second;
        };
        std::vector<Pair> pairs;
        std::vector<char> taken;
        forEachEdge(edges, [&](size_t begin, size_t end) {
            const size_t faces = end - begin;
            if (faces < 2 || faces > kMaxFacesPerEdge)
                return;
            if (2 == faces) {
                if (runsUp(triangles, edges[begin].corner) != runsUp(triangles, edges[begin + 1].corner))
                    links.push_back({ edges[begin].corner, edges[begin + 1].corner });
                return;
            }
            pairs.clear();
            for (size_t i = begin; i < end; ++i) {
                for (size_t j = i + 1; j < end; ++j) {
                    if (runsUp(triangles, edges[i].corner) != runsUp(triangles, edges[j].corner))
                        pairs.push_back({ foldAngle(vertices, triangles[edges[i].corner / 3], triangles[edges[j].corner / 3]), (uint32_t)(i - begin), (uint32_t)(j - begin) });
                }
            }
            std::sort(pairs.begin(), pairs.end(), [](const Pair& a, const Pair& b) {
                return a.angle != b.angle ? a.angle < b.angle : a.first != b.first ? a.first < b.first : a.second < b.second;
            });
            taken.assign(faces, 0);
            for (const Pair& pair : pairs) {
                if (taken[pair.first] || taken[pair.second])
                    continue;
                taken[pair.first] = taken[pair.second] = 1;
                links.push_back({ edges[begin + pair.first].corner, edges[begin + pair.second].corner });
            }
        });
    }

    // --- one vertex per fan ------------------------------------------------------------------------------------------
    // Corners of a vertex that are joined through links form a fan. Every fan gets its own copy of the vertex, so
    // faces that were not paired no longer share the edge, and surfaces that only touch in a point come apart.
    {
        DisjointSets fans(3 * count);
        for (const auto& link : links) {
            const uint32_t t = link.first / 3, k = link.first % 3, u = link.second / 3, m = link.second % 3;
            fans.join(3 * t + k, 3 * u + (m + 1) % 3);
            fans.join(3 * t + (k + 1) % 3, 3 * u + m);
        }
        std::vector<uint32_t> vertexOfFan(3 * count, kNone);
        std::vector<Vec3> split;
        split.reserve(vertices.size());
        for (uint32_t corner = 0; corner < 3 * count; ++corner) {
            const uint32_t root = fans.find(corner);
            if (kNone == vertexOfFan[root]) {
                vertexOfFan[root] = (uint32_t)split.size();
                split.push_back(vertices[triangles[root / 3][root % 3]]);
            }
        }
        for (uint32_t corner = 0; corner < 3 * count; ++corner)
            triangles[corner / 3][corner % 3] = vertexOfFan[fans.find(corner)];
        vertices.swap(split);
    }

    // --- what the core must be able to rely on -----------------------------------------------------------------------
    // No edge with more than two faces, and its two faces run in opposite directions. Fans can leave exceptions in
    // tangled places; a face that is one too many there becomes a loose triangle.
    for (;;) {
        edges = sortedEdges(triangles);
        std::vector<char> loose(count, 0);
        bool any = false;
        forEachEdge(edges, [&](size_t begin, size_t end) {
            bool up = false, down = false;
            for (size_t i = begin; i < end; ++i) {
                bool& direction = runsUp(triangles, edges[i].corner) ? up : down;
                if (direction)
                    any = loose[edges[i].corner / 3] = 1;
                direction = true;
            }
        });
        if (!any)
            break;
        for (size_t t = 0; t < count; ++t) {
            if (!loose[t])
                continue;
            for (uint32_t& corner : triangles[t]) {
                vertices.push_back(vertices[corner]);
                corner = (uint32_t)(vertices.size() - 1);
            }
        }
    }

    // --- islands -----------------------------------------------------------------------------------------------------
    DisjointSets parts(vertices.size());
    for (const Tri& tri : triangles) {
        parts.join(tri[0], tri[1]);
        parts.join(tri[0], tri[2]);
    }
    std::vector<uint32_t> islandOfRoot(vertices.size(), kNone);
    out.island.resize(count);
    for (size_t t = 0; t < count; ++t) {
        const uint32_t root = parts.find(triangles[t][0]);
        if (kNone == islandOfRoot[root]) {
            islandOfRoot[root] = (uint32_t)out.islands.size();
            out.islands.emplace_back();
        }
        out.island[t] = islandOfRoot[root];
    }
    const size_t islandCount = out.islands.size();
    std::vector<double> volume(islandCount, 0.0), turnedArea(islandCount, 0.0);
    std::vector<Vec3> origin(islandCount), weighted(islandCount);
    for (size_t t = 0; t < count; ++t) {
        const Tri& tri = triangles[t];
        const Vec3 &a = vertices[tri[0]], &b = vertices[tri[1]], &c = vertices[tri[2]];
        const uint32_t i = out.island[t];
        Island& island = out.islands[i];
        if (0 == island.triangles)
            origin[i] = a;
        const double area = triangleArea(a, b, c);
        ++island.triangles;
        island.area += area;
        weighted[i] += (a + b + c) * (area / 3.0);
        volume[i] += signedVolume(origin[i], a, b, c);
        turnedArea[i] += flipped[t] ? area : 0.0;
    }
    DisjointSets rims(vertices.size());
    size_t rimVertices = 0, rimJoins = 0;
    std::vector<char> onRim(vertices.size(), 0);
    forEachEdge(edges, [&](size_t begin, size_t end) {
        if (1 != end - begin)
            return;
        const Tri& tri = triangles[edges[begin].corner / 3];
        const uint32_t a = tri[edges[begin].corner % 3], b = tri[(edges[begin].corner % 3 + 1) % 3];
        ++out.boundaryEdges;
        ++out.islands[out.island[edges[begin].corner / 3]].boundaryEdges;
        for (uint32_t v : { a, b }) {
            rimVertices += onRim[v] ? 0 : 1;
            onRim[v] = 1;
        }
        rimJoins += rims.join(a, b) ? 1 : 0;
    });
    out.boundaryLoops = rimVertices - rimJoins;

    // Outward: a closed island by its volume. An open one has no inside, so there the larger part of the area keeps
    // the winding it came with.
    std::vector<char> turn(islandCount, 0);
    for (size_t i = 0; i < islandCount; ++i) {
        Island& island = out.islands[i];
        island.centre = island.area > 0.0 ? weighted[i] / island.area : origin[i];
        turn[i] = 0 == island.boundaryEdges ? volume[i] < 0.0 : turnedArea[i] > 0.5 * island.area;
        out.area += island.area;
    }
    for (size_t t = 0; t < count; ++t) {
        if (turn[out.island[t]])
            flipTriangle(&triangles[t]);
        out.reoriented += (0 != flipped[t]) != (0 != turn[out.island[t]]) ? 1 : 0;
    }

    // No surface area: asked of each part against its own size, not of the file against its bounding box. [Before, a
    // sound model with one stray triangle some million model sizes away was refused with `zero_area`, because its
    // area is nothing beside the square of that diagonal.]
    std::vector<Box> boxes(islandCount);
    for (size_t t = 0; t < count; ++t) {
        for (uint32_t corner : triangles[t])
            boxes[out.island[t]].add(vertices[corner]);
    }
    bool anyArea = false;
    for (size_t i = 0; i < islandCount; ++i) {
        out.islands[i].diagonal = boxes[i].diagonal();
        anyArea = anyArea || out.islands[i].area > 1e-12 * out.islands[i].diagonal * out.islands[i].diagonal;
    }
    if (!anyArea)
        throw noArea;
    if (islandCount > kMaxIslands)
        throw EngineError(ExitBadInput, "too_many_islands", "The mesh has " + std::to_string(islandCount) + " loose parts; the limit is " + std::to_string(kMaxIslands));

    // --- debris ------------------------------------------------------------------------------------------------------
    // An island below 4 e^2 would get fewer than four quads.
    const double smallest = 4.0 * out.area / (double)targetQuads;
    for (Island& island : out.islands) {
        island.skipped = island.area < smallest;
        out.skippedIslands += island.skipped ? 1 : 0;
    }
    {
        Box kept;
        for (size_t i = 0; i < islandCount; ++i) {
            if (!out.islands[i].skipped && !boxes[i].empty()) {
                kept.add(boxes[i].low);
                kept.add(boxes[i].high);
            }
        }
        out.keptDiagonal = kept.diagonal();
    }
    if (out.skippedIslands == islandCount)
        throw EngineError(ExitBadInput, "no_faces", "Every part of the mesh is too small for this quad count");

    out.vertices = std::move(vertices);
    out.triangles = std::move(triangles);
    return out;
}

TriMesh keptMesh(const CleanedMesh& cleaned)
{
    TriMesh mesh;
    mesh.vertices = cleaned.vertices;
    mesh.triangles.reserve(cleaned.triangles.size());
    for (size_t t = 0; t < cleaned.triangles.size(); ++t) {
        if (!cleaned.islands[cleaned.island[t]].skipped)
            mesh.triangles.push_back(cleaned.triangles[t]);
    }
    compactVertices(&mesh);
    return mesh;
}

void compactVertices(TriMesh* mesh)
{
    std::vector<uint32_t> newIndex(mesh->vertices.size(), kNone);
    for (const Tri& tri : mesh->triangles) {
        for (uint32_t corner : tri)
            newIndex[corner] = 0;
    }
    uint32_t count = 0;
    for (size_t i = 0; i < newIndex.size(); ++i) {
        if (kNone == newIndex[i])
            continue;
        mesh->vertices[count] = mesh->vertices[i];
        newIndex[i] = count++;
    }
    mesh->vertices.resize(count);
    for (Tri& tri : mesh->triangles) {
        for (uint32_t& corner : tri)
            corner = newIndex[corner];
    }
}

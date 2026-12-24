// SPDX-License-Identifier: MIT
#include "measure.h"
#include "strokes.h"

#include <algorithm>
#include <cmath>

namespace {

constexpr double kPi = 3.14159265358979323846;

// Of an even number of values, the mean of the two in the middle. Reorders the values.
double median(std::vector<double>* values)
{
    const auto middle = values->begin() + (std::ptrdiff_t)(values->size() / 2);
    std::nth_element(values->begin(), middle, values->end());
    if (1 == values->size() % 2)
        return *middle;
    return 0.5 * (*middle + *std::max_element(values->begin(), middle));
}

// Twice the area times the unit normal, for a triangle or a quad (by its diagonals).
Vec3 faceNormal(const std::vector<Vec3>& vertices, const std::vector<size_t>& face)
{
    if (4 == face.size())
        return cross(vertices[face[2]] - vertices[face[0]], vertices[face[3]] - vertices[face[1]]);
    Vec3 sum;
    for (size_t k = 2; k < face.size(); ++k)
        sum += areaNormal(vertices[face[0]], vertices[face[k - 1]], vertices[face[k]]);
    return sum;
}

}

// --- topology ----------------------------------------------------------------------------------------------------------

Topology measureTopology(const Mesh& mesh)
{
    struct Edge {
        uint32_t low, high, face;
        bool operator<(const Edge& other) const
        {
            return low != other.low ? low < other.low : high != other.high ? high < other.high : face < other.face;
        }
    };
    Topology topology;
    std::vector<Edge> edges;
    edges.reserve(4 * mesh.faces.size());
    for (size_t i = 0; i < mesh.faces.size(); ++i) {
        const auto& face = mesh.faces[i];
        for (size_t k = 0; k < face.size(); ++k) {
            const uint32_t a = (uint32_t)face[k], b = (uint32_t)face[(k + 1) % face.size()];
            if (a != b)
                edges.push_back({ std::min(a, b), std::max(a, b), (uint32_t)i });
        }
        for (size_t k = 2; k < face.size(); ++k)
            topology.area += triangleArea(mesh.vertices[face[0]], mesh.vertices[face[k - 1]], mesh.vertices[face[k]]);
    }
    std::sort(edges.begin(), edges.end());

    DisjointSets faceSets(mesh.faces.size()), vertexSets(mesh.vertices.size());
    std::vector<uint32_t> valence(mesh.vertices.size(), 0);
    std::vector<char> onBoundary(mesh.vertices.size(), 0);
    std::vector<double> lengths;
    lengths.reserve(edges.size() / 2 + 1);
    topology.islands = mesh.faces.size();
    size_t boundaryVertices = 0, boundaryJoins = 0;
    for (size_t begin = 0, end = 0; begin < edges.size(); begin = end) {
        const Edge& edge = edges[begin];
        for (end = begin + 1; end < edges.size() && edges[end].low == edge.low && edges[end].high == edge.high; ++end)
            topology.islands -= faceSets.join(edge.face, edges[end].face) ? 1 : 0;
        ++valence[edge.low];
        ++valence[edge.high];
        lengths.push_back(distance(mesh.vertices[edge.low], mesh.vertices[edge.high]));
        if (1 == end - begin) {
            ++topology.boundaryEdges;
            for (uint32_t vertex : { edge.low, edge.high }) {
                boundaryVertices += onBoundary[vertex] ? 0 : 1;
                onBoundary[vertex] = 1;
            }
            boundaryJoins += vertexSets.join(edge.low, edge.high) ? 1 : 0;
        } else if (end - begin > 2) {
            ++topology.nonmanifoldEdges;
        }
    }
    topology.boundaryLoops = boundaryVertices - boundaryJoins;
    for (size_t i = 0; i < valence.size(); ++i)
        topology.irregularVertices += valence[i] > 0 && 4 != valence[i] && !onBoundary[i] ? 1 : 0;
    if (!lengths.empty())
        topology.medianEdge = median(&lengths);
    return topology;
}

// --- the input surface -------------------------------------------------------------------------------------------------

SurfaceIndex::Hit InputSurface::closest(const Vec3& p, double maxDistance)
{
    if (!m_index)
        m_index.reset(new SurfaceIndex(m_mesh.vertices, m_mesh.triangles));
    return m_index->closest(p, maxDistance);
}

Vec3 InputSurface::normal(uint32_t triangle) const
{
    const Tri& tri = m_mesh.triangles[triangle];
    return unit(areaNormal(m_mesh.vertices[tri[0]], m_mesh.vertices[tri[1]], m_mesh.vertices[tri[2]]));
}

// --- coverage ----------------------------------------------------------------------------------------------------------

namespace {

// SplitMix64: the same numbers on every platform.
struct Random {
    uint64_t state = 0x52657450726F2031ull; // "RetPro 1"
    double next() // 0 <= x < 1
    {
        uint64_t z = (state += 0x9E3779B97F4A7C15ull);
        z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull;
        z = (z ^ (z >> 27)) * 0x94D049BB133111EBull;
        z ^= z >> 31;
        return (double)(z >> 11) * (1.0 / 9007199254740992.0);
    }
};

}

std::vector<SurfaceSample> sampleSurface(const CleanedMesh& mesh, size_t count)
{
    std::vector<SurfaceSample> samples;
    if (mesh.triangles.empty() || 0 == count)
        return samples;
    const auto areaOf = [&](size_t t) {
        const Tri& tri = mesh.triangles[t];
        return triangleArea(mesh.vertices[tri[0]], mesh.vertices[tri[1]], mesh.vertices[tri[2]]);
    };
    double total = 0.0;
    for (size_t t = 0; t < mesh.triangles.size(); ++t)
        total += areaOf(t);
    samples.reserve(count);
    Random random;
    // One sample in each of `count` equal slices of the area, so every region gets its share.
    size_t t = 0;
    double before = 0.0, area = areaOf(0);
    for (size_t k = 0; k < count; ++k) {
        const double at = ((double)k + random.next()) / (double)count * total;
        while (t + 1 < mesh.triangles.size() && before + area <= at) {
            before += area;
            area = areaOf(++t);
        }
        const double root = std::sqrt(random.next()), v = random.next();
        const Tri& tri = mesh.triangles[t];
        const Vec3 &a = mesh.vertices[tri[0]], &b = mesh.vertices[tri[1]], &c = mesh.vertices[tri[2]];
        SurfaceSample sample;
        sample.point = a * (1.0 - root) + b * (root * (1.0 - v)) + c * (root * v);
        sample.normal = unit(areaNormal(a, b, c));
        sample.triangle = (uint32_t)t;
        samples.push_back(sample);
    }
    return samples;
}

CoverageProbe::CoverageProbe(const Mesh& result, double medianEdge, const CleanedMesh& input)
    : m_input(&input)
    , m_medianEdge(medianEdge)
{
    std::vector<Tri> triangles;
    triangles.reserve(2 * result.faces.size());
    for (const auto& face : result.faces) {
        for (size_t k = 2; k < face.size(); ++k) {
            const Tri tri { (uint32_t)face[0], (uint32_t)face[k - 1], (uint32_t)face[k] };
            triangles.push_back(tri);
            m_normals.push_back(unit(areaNormal(result.vertices[tri[0]], result.vertices[tri[1]], result.vertices[tri[2]])));
        }
    }
    m_index = SurfaceIndex(result.vertices, triangles);
}

bool CoverageProbe::covers(const SurfaceSample& sample) const
{
    const double radius = std::max(m_medianEdge, 0.01 * m_input->islands[m_input->island[sample.triangle]].diagonal);
    return (bool)m_index.closest(sample.point, radius, [&](uint32_t triangle) { return dot(m_normals[triangle], sample.normal) > 0.0; });
}

Coverage measureCoverage(const std::vector<SurfaceSample>& samples, const CoverageProbe& probe)
{
    Coverage coverage;
    coverage.covered.resize(samples.size(), 0);
    size_t covered = 0;
    for (size_t i = 0; i < samples.size(); ++i) {
        coverage.covered[i] = probe.covers(samples[i]) ? 1 : 0;
        covered += coverage.covered[i];
    }
    coverage.ratio = samples.empty() ? 0.0 : (double)covered / (double)samples.size();
    return coverage;
}

std::vector<LostPatch> findLostPatches(const std::vector<SurfaceSample>& samples, const std::vector<char>& covered, double inputArea)
{
    std::vector<LostPatch> patches;
    std::vector<uint32_t> open;
    Box box;
    for (size_t i = 0; i < samples.size(); ++i) {
        if (!covered[i]) {
            open.push_back((uint32_t)i);
            box.add(samples[i].point);
        }
    }
    const double link = 4.0 * std::sqrt(inputArea / (double)samples.size());
    const size_t smallest = (size_t)std::ceil(0.002 * (double)samples.size());
    if (open.size() < smallest || !(link > 0.0))
        return patches;

    // Uncovered samples in a grid whose cells are as wide as the linking distance.
    struct Cell {
        int64_t x, y, z;
        uint32_t slot;
        bool operator<(const Cell& other) const
        {
            return x != other.x ? x < other.x : y != other.y ? y < other.y : z != other.z ? z < other.z : slot < other.slot;
        }
    };
    const auto cellOf = [&](const Vec3& p, size_t axis) {
        return (int64_t)std::min(4e18, std::floor((p[axis] - box.low[axis]) / link));
    };
    std::vector<Cell> cells(open.size());
    for (size_t slot = 0; slot < open.size(); ++slot) {
        const Vec3& p = samples[open[slot]].point;
        cells[slot] = { cellOf(p, 0), cellOf(p, 1), cellOf(p, 2), (uint32_t)slot };
    }
    std::sort(cells.begin(), cells.end());
    DisjointSets groups(open.size());
    for (const Cell& cell : cells) {
        const Vec3& p = samples[open[cell.slot]].point;
        for (int64_t dx = -1; dx <= 1; ++dx) {
            for (int64_t dy = -1; dy <= 1; ++dy) {
                for (int64_t dz = -1; dz <= 1; ++dz) {
                    const Cell first { cell.x + dx, cell.y + dy, cell.z + dz, 0 };
                    for (auto other = std::lower_bound(cells.begin(), cells.end(), first);
                         other != cells.end() && other->x == first.x && other->y == first.y && other->z == first.z; ++other) {
                        if (other->slot < cell.slot && distance(samples[open[other->slot]].point, p) < link)
                            groups.join(other->slot, cell.slot);
                    }
                }
            }
        }
    }
    std::vector<uint32_t> size(open.size(), 0);
    std::vector<Vec3> sum(open.size());
    for (uint32_t slot = 0; slot < open.size(); ++slot) {
        const uint32_t root = groups.find(slot);
        ++size[root];
        sum[root] += samples[open[slot]].point;
    }
    std::vector<uint32_t> roots;
    for (uint32_t slot = 0; slot < open.size(); ++slot) {
        if (size[slot] >= smallest && size[slot] > 0)
            roots.push_back(slot);
    }
    std::sort(roots.begin(), roots.end(), [&](uint32_t a, uint32_t b) { return size[a] != size[b] ? size[a] > size[b] : a < b; });
    for (uint32_t root : roots) {
        LostPatch patch;
        patch.centre = sum[root] / (double)size[root];
        patch.areaRatio = (double)size[root] / (double)samples.size();
        patches.push_back(patch);
    }
    return patches;
}

std::vector<LostIsland> findLostIslands(const CleanedMesh& mesh, const std::vector<SurfaceSample>& samples, const Mesh& result, double medianEdge, InputSurface* input)
{
    const size_t count = mesh.islands.size();
    constexpr uint32_t kNobody = 0xFFFFFFFFu;

    // --- the loose pieces of the result --------------------------------------------------------------------------------
    DisjointSets joined(result.vertices.size());
    for (const auto& face : result.faces) {
        for (size_t k = 1; k < face.size(); ++k)
            joined.join((uint32_t)face[0], (uint32_t)face[k]);
    }
    std::vector<uint32_t> pieceOfVertex(result.vertices.size(), kNobody), pieceOfFace(result.faces.size(), kNobody);
    std::vector<Box> pieceBox;
    std::vector<uint32_t> pieceFaces;
    for (size_t f = 0; f < result.faces.size(); ++f) {
        const auto& face = result.faces[f];
        if (face.empty())
            continue;
        const uint32_t root = joined.find((uint32_t)face[0]);
        if (kNobody == pieceOfVertex[root]) {
            pieceOfVertex[root] = (uint32_t)pieceBox.size();
            pieceBox.emplace_back();
            pieceFaces.push_back(0);
        }
        const uint32_t piece = pieceOfFace[f] = pieceOfVertex[root];
        ++pieceFaces[piece];
        for (size_t corner : face)
            pieceBox[piece].add(result.vertices[corner]);
    }
    const size_t pieces = pieceBox.size();

    // --- whose piece it is ---------------------------------------------------------------------------------------------
    // By the middles of up to 64 of its faces, each with the weight of its area. A crumb is nobody's.
    std::vector<uint32_t> owner(pieces, kNobody);
    {
        const uint32_t votes = 64;
        struct Vote {
            uint32_t piece, island;
            double weight;
        };
        std::vector<Vote> cast;
        std::vector<uint32_t> seen(pieces, 0);
        for (size_t f = 0; f < result.faces.size(); ++f) {
            const uint32_t piece = pieceOfFace[f];
            if (kNobody == piece || pieceBox[piece].diagonal() < medianEdge)
                continue;
            if (1 == count) {
                owner[piece] = 0;
                continue;
            }
            const uint64_t n = pieceFaces[piece], k = seen[piece]++;
            if ((k + 1) * votes / n == k * votes / n && n > votes)
                continue;
            const auto& face = result.faces[f];
            Vec3 middle;
            for (size_t corner : face)
                middle += result.vertices[corner];
            const SurfaceIndex::Hit hit = input->closest(middle / (double)face.size());
            if (hit)
                cast.push_back({ piece, mesh.island[hit.triangle], length(faceNormal(result.vertices, face)) });
        }
        std::sort(cast.begin(), cast.end(), [](const Vote& a, const Vote& b) { return a.piece != b.piece ? a.piece < b.piece : a.island < b.island; });
        std::vector<double> most(pieces, 0.0);
        for (size_t begin = 0, end = 0; begin < cast.size(); begin = end) {
            double weight = 0.0;
            for (end = begin; end < cast.size() && cast[end].piece == cast[begin].piece && cast[end].island == cast[begin].island; ++end)
                weight += cast[end].weight;
            if (kNobody == owner[cast[begin].piece] || weight > most[cast[begin].piece]) {
                owner[cast[begin].piece] = cast[begin].island;
                most[cast[begin].piece] = weight;
            }
        }
    }

    // --- the faces that can cover a part -------------------------------------------------------------------------------
    std::vector<Tri> triangles;
    std::vector<Vec3> normals;
    std::vector<uint32_t> ownerOfTriangle;
    for (size_t f = 0; f < result.faces.size(); ++f) {
        const auto& face = result.faces[f];
        if (kNobody == pieceOfFace[f] || kNobody == owner[pieceOfFace[f]])
            continue;
        for (size_t k = 2; k < face.size(); ++k) {
            const Tri tri { (uint32_t)face[0], (uint32_t)face[k - 1], (uint32_t)face[k] };
            triangles.push_back(tri);
            normals.push_back(unit(areaNormal(result.vertices[tri[0]], result.vertices[tri[1]], result.vertices[tri[2]])));
            ownerOfTriangle.push_back(owner[pieceOfFace[f]]);
        }
    }
    const SurfaceIndex index(result.vertices, triangles);
    std::vector<Box> islandBox(count);
    for (size_t t = 0; t < mesh.triangles.size(); ++t) {
        for (uint32_t corner : mesh.triangles[t])
            islandBox[mesh.island[t]].add(mesh.vertices[corner]);
    }
    const double reach = std::max(medianEdge, 0.01 * mesh.keptDiagonal);
    const auto covers = [&](uint32_t island, const Vec3& point, const Vec3& normal) {
        const double radius = std::min(reach, 0.15 * islandBox[island].diagonal());
        return (bool)index.closest(point, radius, [&](uint32_t triangle) { return ownerOfTriangle[triangle] == island && dot(normals[triangle], normal) > 0.0; });
    };

    std::vector<uint32_t> tested(count, 0), good(count, 0);
    for (size_t i = 0; i < samples.size(); ++i)
        ++tested[mesh.island[samples[i].triangle]];
    // An island that is too small to have caught samples is probed at up to 16 of its triangles.
    const uint32_t fewSamples = 4, probes = 16;
    std::vector<char> small(count, 0);
    bool anySmall = false;
    for (size_t i = 0; i < count; ++i) {
        if (tested[i] < fewSamples) {
            small[i] = 1;
            anySmall = true;
            tested[i] = 0;
        }
    }
    for (size_t i = 0; i < samples.size(); ++i) {
        const uint32_t island = mesh.island[samples[i].triangle];
        if (!small[island])
            good[island] += covers(island, samples[i].point, samples[i].normal) ? 1 : 0;
    }
    if (anySmall) {
        std::vector<size_t> seen(count, 0);
        for (size_t t = 0; t < mesh.triangles.size(); ++t) {
            const uint32_t island = mesh.island[t];
            if (!small[island])
                continue;
            const size_t n = mesh.islands[island].triangles, k = seen[island]++;
            if ((k + 1) * probes / n == k * probes / n && n > probes)
                continue;
            const Tri& tri = mesh.triangles[t];
            const Vec3 &a = mesh.vertices[tri[0]], &b = mesh.vertices[tri[1]], &c = mesh.vertices[tri[2]];
            ++tested[island];
            good[island] += covers(island, (a + b + c) / 3.0, unit(areaNormal(a, b, c))) ? 1 : 0;
        }
    }
    std::vector<LostIsland> lost;
    std::vector<uint32_t> order;
    for (uint32_t i = 0; i < count; ++i) {
        if (tested[i] > 0 && 2 * good[i] < tested[i])
            order.push_back(i);
    }
    std::sort(order.begin(), order.end(), [&](uint32_t a, uint32_t b) {
        return mesh.islands[a].area != mesh.islands[b].area ? mesh.islands[a].area > mesh.islands[b].area : a < b;
    });
    for (uint32_t i : order) {
        LostIsland island;
        island.centre = mesh.islands[i].centre;
        island.areaRatio = mesh.islands[i].area / mesh.area;
        island.coverage = (double)good[i] / (double)tested[i];
        island.skipped = mesh.islands[i].skipped;
        lost.push_back(island);
    }
    return lost;
}

// --- openings ----------------------------------------------------------------------------------------------------------

// A stretch of a rim of this many vertices in a row, all away from the input's rims, is a tear into that rim.
constexpr uint32_t kTearNodes = 2;
// A vertex of the result's rim lies on the input's own rim when it is no farther from it than this share of the reach
// (so half an edge of the 1.5 that the reach is).
constexpr double kOnRim = 1.0 / 3.0;

size_t countNewOpenings(const CleanedMesh& input, const Mesh& result, double medianEdge)
{
    struct Edge {
        uint32_t low, high;
        bool operator<(const Edge& other) const { return low != other.low ? low < other.low : high < other.high; }
        bool operator==(const Edge& other) const { return low == other.low && high == other.high; }
    };
    // Edges that occur once.
    const auto single = [](std::vector<Edge>* edges) {
        std::sort(edges->begin(), edges->end());
        size_t kept = 0;
        for (size_t begin = 0, end = 0; begin < edges->size(); begin = end) {
            for (end = begin + 1; end < edges->size() && (*edges)[end] == (*edges)[begin]; ++end) { }
            if (1 == end - begin)
                (*edges)[kept++] = (*edges)[begin];
        }
        edges->resize(kept);
    };

    // --- the rims of the result, loop by loop --------------------------------------------------------------------------
    std::vector<Edge> rims;
    for (const auto& face : result.faces) {
        for (size_t k = 0; k < face.size(); ++k) {
            const uint32_t a = (uint32_t)face[k], b = (uint32_t)face[(k + 1) % face.size()];
            if (a != b)
                rims.push_back({ std::min(a, b), std::max(a, b) });
        }
    }
    single(&rims);
    if (rims.empty())
        return 0;
    constexpr uint32_t kNobody = 0xFFFFFFFFu;

    // A rim runs through nodes. A node is a vertex, except where more than two rim edges meet: there rims touch in a
    // point (a hole that reaches the rim with one corner), and every rim edge gets a node of its own at that vertex,
    // so that the rims come apart there and each stretch between such points is judged as a loop. `lowNode` and
    // `highNode` are the ends of each rim edge.
    const size_t vertexCount = result.vertices.size();
    std::vector<uint32_t> nodeVertex(vertexCount);
    for (uint32_t v = 0; v < vertexCount; ++v)
        nodeVertex[v] = v;
    std::vector<uint32_t> lowNode(rims.size()), highNode(rims.size());
    {
        std::vector<uint32_t> degree(vertexCount, 0);
        for (const Edge& edge : rims) {
            ++degree[edge.low];
            ++degree[edge.high];
        }
        for (size_t i = 0; i < rims.size(); ++i) {
            lowNode[i] = rims[i].low;
            highNode[i] = rims[i].high;
            if (degree[rims[i].low] > 2) {
                lowNode[i] = (uint32_t)nodeVertex.size();
                nodeVertex.push_back(rims[i].low);
            }
            if (degree[rims[i].high] > 2) {
                highNode[i] = (uint32_t)nodeVertex.size();
                nodeVertex.push_back(rims[i].high);
            }
        }
    }
    const size_t nodeCount = nodeVertex.size();
    DisjointSets loops(nodeCount);
    for (size_t i = 0; i < rims.size(); ++i)
        loops.join(lowNode[i], highNode[i]);
    std::vector<uint32_t> loopOf(nodeCount, kNobody);
    std::vector<double> loopLength;
    std::vector<uint32_t> loopEdges;
    for (size_t i = 0; i < rims.size(); ++i) {
        const uint32_t root = loops.find(lowNode[i]);
        if (kNobody == loopOf[root]) {
            loopOf[root] = (uint32_t)loopLength.size();
            loopLength.push_back(0.0);
            loopEdges.push_back(0);
        }
        loopLength[loopOf[root]] += distance(result.vertices[rims[i].low], result.vertices[rims[i].high]);
        ++loopEdges[loopOf[root]];
    }
    const size_t loopCount = loopLength.size();

    // --- the rims of the input: of what was remeshed, so debris has none ----------------------------------------------
    std::vector<Edge> openings;
    for (size_t t = 0; t < input.triangles.size(); ++t) {
        const Tri& tri = input.triangles[t];
        for (size_t k = 0; k < 3; ++k)
            openings.push_back({ std::min(tri[k], tri[(k + 1) % 3]), std::max(tri[k], tri[(k + 1) % 3]) });
    }
    single(&openings);
    {
        std::vector<char> ofDebris(input.vertices.size(), 0);
        for (size_t t = 0; t < input.triangles.size(); ++t) {
            if (input.islands[input.island[t]].skipped) {
                for (uint32_t corner : input.triangles[t])
                    ofDebris[corner] = 1;
            }
        }
        openings.erase(std::remove_if(openings.begin(), openings.end(), [&](const Edge& edge) { return 0 != ofDebris[edge.low]; }), openings.end());
    }
    if (openings.empty())
        return loopCount;
    DisjointSets inputLoops(input.vertices.size());
    std::vector<Tri> segments(openings.size());
    for (size_t i = 0; i < openings.size(); ++i) {
        inputLoops.join(openings[i].low, openings[i].high);
        segments[i] = { openings[i].low, openings[i].high, openings[i].high };
    }
    const SurfaceIndex index(input.vertices, segments);

    // --- whose loop it is ----------------------------------------------------------------------------------------------
    struct Vote {
        uint32_t loop, opening;
        bool operator<(const Vote& other) const { return loop != other.loop ? loop < other.loop : opening < other.opening; }
    };
    std::vector<Vote> votes;
    std::vector<uint32_t> vertices(loopCount, 0), near(loopCount, 0);
    std::vector<char> onRim(loopCount, 1); // every vertex of the loop lies on the input's own rim: within kOnRim of the reach
    // The nodes of the rims, each once.
    std::vector<uint32_t> rimNodes;
    rimNodes.reserve(2 * rims.size());
    for (size_t i = 0; i < rims.size(); ++i) {
        rimNodes.push_back(lowNode[i]);
        rimNodes.push_back(highNode[i]);
    }
    std::sort(rimNodes.begin(), rimNodes.end());
    rimNodes.erase(std::unique(rimNodes.begin(), rimNodes.end()), rimNodes.end());
    std::vector<char> far(nodeCount, 0);
    for (uint32_t node : rimNodes) {
        const uint32_t loop = loopOf[loops.find(node)];
        const double reach = 1.5 * std::max(medianEdge, loopLength[loop] / (double)loopEdges[loop]);
        ++vertices[loop];
        const SurfaceIndex::Hit hit = index.closest(result.vertices[nodeVertex[node]], reach);
        if (hit) {
            ++near[loop];
            votes.push_back({ loop, inputLoops.find(openings[hit.triangle].low) });
            if (hit.distance > kOnRim * reach)
                onRim[loop] = 0;
        } else {
            far[node] = 1;
            onRim[loop] = 0;
        }
    }
    std::sort(votes.begin(), votes.end());
    std::vector<uint32_t> owner(loopCount, kNobody), most(loopCount, 0);
    for (size_t begin = 0, end = 0; begin < votes.size(); begin = end) {
        for (end = begin; end < votes.size() && votes[end].loop == votes[begin].loop && votes[end].opening == votes[begin].opening; ++end) { }
        if (end - begin > most[votes[begin].loop]) {
            most[votes[begin].loop] = (uint32_t)(end - begin);
            owner[votes[begin].loop] = votes[begin].opening;
        }
    }
    size_t fresh = 0;
    std::vector<char> owned(loopCount, 0);
    for (size_t loop = 0; loop < loopCount; ++loop) {
        if (2 * near[loop] < vertices[loop] || kNobody == owner[loop])
            ++fresh;
        else
            owned[loop] = 1;
    }
    // Of several loops that belong to one opening of the input all but one are new: a hole torn beside a rim. One
    // kind is not: where the rim of the result touches itself in a vertex, the loops above came apart there, and a
    // piece that was tied off in this way and lies on the input's own rim with every vertex is that rim, not a hole
    // beside it. [An opening with 16 teeth narrower than a quad, hard-surface core at 1200 quads: the rim followed
    // the teeth and touched itself once between two of them; the piece of 11 vertices beyond that point, none more
    // than 0.2 edges from the input's rim, was counted as a second loop of the opening and the report said
    // new_openings for a result with exactly the two loops of the input.] So the pieces of one rim (joined through
    // vertices) that belong to one opening count as one loop, the largest of them, plus one for every other piece
    // that leaves the input's rim: a hole that reaches the rim with one corner has vertices a whole edge away from it.
    {
        DisjointSets joined(vertexCount); // rims as they are joined through vertices
        for (const Edge& edge : rims)
            joined.join(edge.low, edge.high);
        std::vector<uint32_t> rimOf(loopCount, kNobody);
        for (size_t i = 0; i < rims.size(); ++i)
            rimOf[loopOf[loops.find(lowNode[i])]] = joined.find(rims[i].low);
        struct Piece {
            uint32_t opening, rim, size, loop;
            bool onRim;
            // The largest piece of a rim first; of two as large the one on the input's rim.
            bool operator<(const Piece& other) const
            {
                if (opening != other.opening)
                    return opening < other.opening;
                if (rim != other.rim)
                    return rim < other.rim;
                if (size != other.size)
                    return size > other.size;
                return onRim != other.onRim ? onRim : loop < other.loop;
            }
        };
        std::vector<Piece> pieces;
        for (size_t loop = 0; loop < loopCount; ++loop) {
            if (owned[loop])
                pieces.push_back({ owner[loop], rimOf[loop], vertices[loop], (uint32_t)loop, 0 != onRim[loop] });
        }
        std::sort(pieces.begin(), pieces.end());
        for (size_t i = 1; i < pieces.size(); ++i) {
            if (pieces[i].opening != pieces[i - 1].opening)
                continue; // the first loop of an opening is the opening itself
            const bool sameRim = pieces[i].rim == pieces[i - 1].rim;
            if (!sameRim || !pieces[i].onRim) {
                ++fresh;
                owned[pieces[i].loop] = 0; // counted: the stretches below are tears into a loop that is an opening
            }
        }
    }

    // --- tears that run into a rim -------------------------------------------------------------------------------------
    // A slit or a bite that starts at an opening of the input is part of that opening's loop, and most of the loop
    // still lies at the opening. What gives it away is a stretch of the loop that leaves the input's rim: nodes in a
    // row, joined by rim edges, that are all farther than the reach from every boundary edge of the input. Each such
    // stretch of kTearNodes or more in a loop that was not counted above is a new opening. [Before, a sleeve slit
    // open over 35 quads from its rim, and a bite of 2 by 18 quads, came back without a warning.]
    DisjointSets stretches(nodeCount);
    for (size_t i = 0; i < rims.size(); ++i) {
        if (far[lowNode[i]] && far[highNode[i]])
            stretches.join(lowNode[i], highNode[i]);
    }
    std::vector<uint32_t> stretchSize(nodeCount, 0);
    for (uint32_t node : rimNodes) {
        if (!far[node] || !owned[loopOf[loops.find(node)]])
            continue;
        if (kTearNodes == ++stretchSize[stretches.find(node)])
            ++fresh;
    }
    return fresh;
}

// --- strokes -----------------------------------------------------------------------------------------------------------

namespace {

// A point of an intended stroke.
struct StrokeSample {
    Vec3 point, tangent, normal; // the normal is null when nobody knows it
    uint32_t stroke = 0;
};

// Points as triangles that repeat one corner.
SurfaceIndex pointIndex(const std::vector<StrokeSample>& samples)
{
    std::vector<Vec3> points(samples.size());
    std::vector<Tri> triangles(samples.size());
    for (size_t i = 0; i < samples.size(); ++i) {
        points[i] = samples[i].point;
        triangles[i] = { (uint32_t)i, (uint32_t)i, (uint32_t)i };
    }
    return SurfaceIndex(points, triangles);
}

std::vector<double> evenParameters(size_t count, bool closed)
{
    std::vector<double> parameters(count, 0.0);
    const double steps = (double)(closed ? count : count > 1 ? count - 1 : 1);
    for (size_t i = 0; i < count; ++i)
        parameters[i] = (double)i / steps;
    return parameters;
}

// The normals of the file at the arc parameters `at`; where the file has none, that of the nearest input face.
// The search has a limit, the size of the input: a point farther away than that is on no surface, and from very far
// away every triangle is equally near, so the tree could skip nothing [a LOOP stroke from x = 3e38 to -3e38 has a
// million samples and kept the engine in "Measuring result" for more than 100 s].
std::vector<Vec3> normalsAlong(const StrokePiece& piece, const std::vector<Vec3>& points, const std::vector<double>& at, InputSurface* input)
{
    const std::vector<double> parameters = strokes::arcParameters(piece.points, piece.closed);
    std::vector<Vec3> normals(points.size());
    const double limit = nullptr != input ? input->mesh().diagonal : 0.0;
    for (size_t i = 0; i < points.size(); ++i) {
        normals[i] = unit(strokes::valueAt(piece.normals, parameters, piece.closed, at[i]));
        if (isNull(normals[i]) && nullptr != input) {
            const SurfaceIndex::Hit hit = input->closest(points[i], limit);
            if (hit)
                normals[i] = input->normal(hit.triangle);
        }
    }
    return normals;
}

// Angle between two directions without regard to their sign, in degrees: 0 to 90.
double lineAngle(const Vec3& a, const Vec3& b)
{
    return std::acos(std::min(1.0, std::abs(dot(a, b)))) * 180.0 / kPi;
}

}

std::vector<StrokeMetrics> measureStrokes(const std::vector<StrokeInput>& strokeInputs, const Mesh& result, double nominalEdge, double medianEdge, InputSurface* input)
{
    std::vector<StrokeMetrics> metrics(strokeInputs.size());
    if (strokeInputs.empty())
        return metrics;
    const double h = nominalEdge, spacing = strokes::kSampleSpacing * h;

    // --- the intended strokes ------------------------------------------------------------------------------------------
    std::vector<StrokeSample> flowSamples; // strong filter: FLOW and LOOP
    std::vector<std::vector<StrokeSample>> loopSamples(strokeInputs.size()); // light filter with strong tangents: LOOP
    std::vector<std::vector<StrokeSample>> paintSamples(strokeInputs.size()), paintWhole(strokeInputs.size()); // DENSITY
    double widest = 0.0;
    for (size_t s = 0; s < strokeInputs.size(); ++s) {
        const StrokeInput& stroke = strokeInputs[s];
        if (StrokeSeam == stroke.type)
            continue;
        const auto sample = [&](const StrokePiece& piece, int rounds, int passes, std::vector<StrokeSample>* out, std::vector<Vec3>* tangentsOut) {
            const std::vector<Vec3> points = strokes::resample(strokes::lowPass(piece.points, piece.closed, h, rounds, passes), piece.closed, spacing);
            const std::vector<Vec3> tangents = strokes::tangents(points, piece.closed);
            const std::vector<Vec3> normals = normalsAlong(piece, points, evenParameters(points.size(), piece.closed), input);
            for (size_t i = 0; i < points.size(); ++i) {
                StrokeSample one;
                one.point = points[i];
                one.tangent = tangents[i];
                one.normal = normals[i];
                one.stroke = (uint32_t)s;
                out->push_back(one);
            }
            if (nullptr != tangentsOut)
                *tangentsOut = tangents;
        };
        if (StrokeDensity == stroke.type) {
            for (const StrokePiece& piece : stroke.pieces)
                sample(piece, strokes::kStrongRounds, strokes::kStrongPasses, &paintSamples[s], nullptr);
            for (const StrokePiece& piece : stroke.whole)
                sample(piece, strokes::kStrongRounds, strokes::kStrongPasses, &paintWhole[s], nullptr);
            continue;
        }
        for (const StrokePiece& piece : stroke.pieces) {
            std::vector<Vec3> strongTangents;
            sample(piece, strokes::kStrongRounds, strokes::kStrongPasses, &flowSamples, &strongTangents);
            if (StrokeLoop != stroke.type)
                continue;
            // Positions of the light filter, which does not shrink a small loop, with the calmer tangents of the
            // strong one at the same share of the length.
            const size_t first = loopSamples[s].size();
            sample(piece, strokes::kLightRounds, strokes::kLightPasses, &loopSamples[s], nullptr);
            const size_t count = loopSamples[s].size() - first;
            const std::vector<double> strongAt = evenParameters(strongTangents.size(), piece.closed), lightAt = evenParameters(count, piece.closed);
            for (size_t i = 0; i < count; ++i)
                loopSamples[s][first + i].tangent = unit(strokes::valueAt(strongTangents, strongAt, piece.closed, lightAt[i]));
        }
        widest = std::max(widest, stroke.radius);
    }

    // --- the result ----------------------------------------------------------------------------------------------------
    struct Edge {
        uint32_t a, b;
        bool operator<(const Edge& other) const { return a != other.a ? a < other.a : b < other.b; }
        bool operator==(const Edge& other) const { return a == other.a && b == other.b; }
    };
    std::vector<Edge> edges;
    std::vector<Vec3> vertexNormals(result.vertices.size());
    for (const auto& face : result.faces) {
        const Vec3 normal = faceNormal(result.vertices, face);
        for (size_t k = 0; k < face.size(); ++k) {
            const uint32_t a = (uint32_t)face[k], b = (uint32_t)face[(k + 1) % face.size()];
            vertexNormals[a] += normal;
            if (a != b)
                edges.push_back({ std::min(a, b), std::max(a, b) });
        }
    }
    std::sort(edges.begin(), edges.end());
    edges.erase(std::unique(edges.begin(), edges.end()), edges.end());
    std::vector<Vec3> middles(edges.size()), directions(edges.size()), edgeNormals(edges.size());
    std::vector<double> lengths(edges.size());
    for (size_t e = 0; e < edges.size(); ++e) {
        const Vec3 &a = result.vertices[edges[e].a], &b = result.vertices[edges[e].b];
        middles[e] = (a + b) * 0.5;
        lengths[e] = distance(a, b);
        directions[e] = unit(b - a);
        edgeNormals[e] = unit(vertexNormals[edges[e].a] + vertexNormals[edges[e].b]);
    }

    // --- flow error ----------------------------------------------------------------------------------------------------
    const SurfaceIndex flowIndex = pointIndex(flowSamples);
    {
        std::vector<double> sum(strokeInputs.size(), 0.0), weight(strokeInputs.size(), 0.0);
        std::vector<size_t> used(strokeInputs.size(), 0);
        for (size_t e = 0; e < edges.size() && !flowSamples.empty(); ++e) {
            if (!(lengths[e] > 0.0) || isNull(edgeNormals[e]))
                continue;
            // The nearest sample of all strokes decides which stroke the edge belongs to.
            const SurfaceIndex::Hit hit = flowIndex.closest(middles[e], widest);
            if (!hit)
                continue;
            const StrokeSample& sample = flowSamples[hit.triangle];
            const Vec3& normal = edgeNormals[e];
            if (!(hit.distance < strokeInputs[sample.stroke].radius) || isNull(sample.tangent))
                continue;
            if (!isNull(sample.normal) && !(dot(normal, sample.normal) > 0.0))
                continue; // the other side of a thin part
            if (!(std::abs(dot(sample.tangent, normal)) < 0.8))
                continue;
            const Vec3 along = unit(sample.tangent - normal * dot(sample.tangent, normal)), across = cross(normal, along);
            double angle = std::fmod(std::atan2(dot(directions[e], across), dot(directions[e], along)) * 180.0 / kPi, 90.0);
            if (angle < 0.0)
                angle += 90.0;
            sum[sample.stroke] += std::min(angle, 90.0 - angle) * lengths[e];
            weight[sample.stroke] += lengths[e];
            ++used[sample.stroke];
        }
        for (size_t s = 0; s < strokeInputs.size(); ++s) {
            if (used[s] >= 4 && weight[s] > 0.0) {
                metrics[s].hasFlowError = true;
                metrics[s].flowError = sum[s] / weight[s];
            }
        }
    }

    // --- loop coverage -------------------------------------------------------------------------------------------------
    SurfaceIndex edgeIndex;
    {
        std::vector<Tri> segments(edges.size());
        for (size_t e = 0; e < edges.size(); ++e)
            segments[e] = { edges[e].a, edges[e].b, edges[e].b };
        edgeIndex = SurfaceIndex(result.vertices, segments);
    }
    const double near = 0.15 * medianEdge, aligned = std::cos(20.0 * kPi / 180.0);
    for (size_t s = 0; s < strokeInputs.size(); ++s) {
        if (loopSamples[s].empty())
            continue;
        size_t onEdge = 0;
        for (const StrokeSample& sample : loopSamples[s]) {
            if (isNull(sample.tangent))
                continue;
            onEdge += edgeIndex.closest(sample.point, near, [&](uint32_t e) { return std::abs(dot(directions[e], sample.tangent)) > aligned; }) ? 1 : 0;
        }
        metrics[s].hasLoopCoverage = true;
        metrics[s].loopCoverage = (double)onEdge / (double)loopSamples[s].size();
    }

    // --- achieved size -------------------------------------------------------------------------------------------------
    {
        // Edges that no paint reaches: farther than 1.3 radius from every density stroke, on either side.
        std::vector<char> painted(edges.size(), 0);
        bool anyPaint = false;
        for (size_t s = 0; s < strokeInputs.size(); ++s) {
            if (paintWhole[s].empty())
                continue;
            anyPaint = true;
            const SurfaceIndex index = pointIndex(paintWhole[s]);
            for (size_t e = 0; e < edges.size(); ++e) {
                if (!painted[e] && index.closest(middles[e], 1.3 * strokeInputs[s].radius))
                    painted[e] = 1;
            }
        }
        std::vector<double> outside;
        for (size_t e = 0; e < edges.size() && anyPaint; ++e) {
            if (!painted[e] && lengths[e] > 0.0)
                outside.push_back(lengths[e]);
        }
        const double plain = outside.size() >= 8 ? median(&outside) : 0.0;
        for (size_t s = 0; s < strokeInputs.size(); ++s) {
            if (paintSamples[s].empty() || !(plain > 0.0))
                continue;
            const SurfaceIndex index = pointIndex(paintSamples[s]);
            std::vector<double> inside;
            for (size_t e = 0; e < edges.size(); ++e) {
                if (!(lengths[e] > 0.0))
                    continue;
                const SurfaceIndex::Hit hit = index.closest(middles[e], 0.7 * strokeInputs[s].radius);
                if (!hit)
                    continue;
                // Paint does not go through a thin part: the core skips samples that look the other way.
                const Vec3& normal = paintSamples[s][hit.triangle].normal;
                if (isNull(normal) || isNull(edgeNormals[e]) || dot(normal, edgeNormals[e]) > 0.0)
                    inside.push_back(lengths[e]);
            }
            if (inside.size() >= 8) {
                metrics[s].hasSize = true;
                metrics[s].sizeAchieved = median(&inside) / plain;
            }
        }
    }

    // --- why a stroke may not be followed ------------------------------------------------------------------------------
    // conflict: another flow or loop stroke passes within half an edge at 20 to 70 degrees.
    for (const StrokeSample& sample : flowSamples) {
        if (metrics[sample.stroke].conflict || isNull(sample.tangent))
            continue;
        metrics[sample.stroke].conflict = (bool)flowIndex.closest(sample.point, 0.5 * h, [&](uint32_t other) {
            if (flowSamples[other].stroke == sample.stroke || isNull(flowSamples[other].tangent))
                return false;
            const double angle = lineAngle(sample.tangent, flowSamples[other].tangent);
            return angle >= 20.0 && angle <= 70.0;
        });
    }
    for (size_t s = 0; s < strokeInputs.size(); ++s) {
        const StrokeInput& stroke = strokeInputs[s];
        if (StrokeSeam == stroke.type)
            continue;
        if (StrokeDensity != stroke.type)
            metrics[s].tooFewQuads = stroke.length < 4.0 * medianEdge || (stroke.closed && stroke.length / (2.0 * kPi) < 4.0 * medianEdge);
        // off_surface: more than half of its points are farther than 2 quad edges from the input.
        size_t points = 0, far = 0;
        for (const StrokePiece& piece : stroke.whole) {
            for (const Vec3& p : piece.points) {
                ++points;
                far += nullptr != input && !input->closest(p, 2.0 * h) ? 1 : 0;
            }
        }
        metrics[s].offSurface = 2 * far > points;
    }
    return metrics;
}

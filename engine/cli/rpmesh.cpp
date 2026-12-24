// SPDX-License-Identifier: MIT
#include "rpmesh.h"
#include "events.h"
#include "platform.h"

#include <cmath>
#include <cstdint>
#include <cstring>

static constexpr uint64_t kHeaderSize = 64;
static constexpr uint64_t kCountLimit = 1ull << 31;

// The user sees the file name; the log gets the whole path.
static EngineError fileError(const char* code, const char* action, const std::string& path)
{
    std::fprintf(stderr, "%s: %s\n", action, path.c_str());
    return EngineError(ExitIo, code, std::string(action) + " " + path.substr(path.find_last_of("/\\") + 1));
}

std::vector<unsigned char> readFile(const std::string& path)
{
    std::FILE* file = platform::openFile(path, "rb");
    if (nullptr == file)
        throw fileError("read_failed", "Cannot open", path);
    std::vector<unsigned char> bytes;
    size_t used = 0;
    for (;;) {
        bytes.resize(used + (used < (1u << 20) ? (1u << 20) : used));
        const size_t got = std::fread(bytes.data() + used, 1, bytes.size() - used, file);
        used += got;
        if (0 == got)
            break;
    }
    const bool failed = 0 != std::ferror(file);
    std::fclose(file);
    if (failed)
        throw fileError("read_failed", "Cannot read", path);
    bytes.resize(used);
    return bytes;
}

void writeFile(const std::string& path, const std::vector<unsigned char>& bytes)
{
    std::FILE* file = platform::openFile(path, "wb");
    if (nullptr == file)
        throw fileError("write_failed", "Cannot write", path);
    bool ok = bytes.size() == std::fwrite(bytes.data(), 1, bytes.size(), file);
    ok = 0 == std::fflush(file) && ok;
    ok = 0 == std::fclose(file) && ok;
    if (!ok) {
        platform::removeFile(path);
        throw fileError("write_failed", "Cannot write", path);
    }
}

uint32_t loadU32(const unsigned char* b)
{
    return (uint32_t)b[0] | (uint32_t)b[1] << 8 | (uint32_t)b[2] << 16 | (uint32_t)b[3] << 24;
}

uint64_t loadU64(const unsigned char* b)
{
    return (uint64_t)loadU32(b) | (uint64_t)loadU32(b + 4) << 32;
}

float loadF32(const unsigned char* b)
{
    const uint32_t bits = loadU32(b);
    float value;
    std::memcpy(&value, &bits, sizeof value);
    return value;
}

namespace {

// The checked layout of a mesh file: everything that makes it `bad_mesh`.
struct Layout {
    uint64_t vertexCount = 0, faceCount = 0, cornerCount = 0;
    const unsigned char* positions = nullptr;
    const unsigned char* offsets = nullptr;
    const unsigned char* corners = nullptr;
};

void require(bool condition, const char* problem)
{
    if (!condition)
        throw EngineError(ExitBadInput, "bad_mesh", std::string("The mesh file is damaged: ") + problem);
}

Layout parseLayout(const std::vector<unsigned char>& bytes)
{
    const unsigned char* data = bytes.data();
    require(bytes.size() >= 4 && 0 == std::memcmp(data, "RPMF", 4), "wrong file type");
    require(bytes.size() >= kHeaderSize, "too short");
    require(1 == loadU32(data + 4), "unknown version");
    const uint64_t headerSize = loadU32(data + 12);
    require(headerSize >= kHeaderSize, "bad header size");
    Layout layout;
    layout.vertexCount = loadU64(data + 16);
    layout.faceCount = loadU64(data + 24);
    layout.cornerCount = loadU64(data + 32);
    require(layout.vertexCount < kCountLimit && layout.faceCount < kCountLimit && layout.cornerCount < kCountLimit, "too many elements");
    // Cannot overflow, because every count is below 2^31.
    require(bytes.size() >= headerSize + 12 * layout.vertexCount + 4 * (layout.faceCount + 1) + 4 * layout.cornerCount, "too short");

    layout.positions = data + headerSize;
    layout.offsets = layout.positions + 12 * layout.vertexCount;
    layout.corners = layout.offsets + 4 * (layout.faceCount + 1);
    require(0 == loadU32(layout.offsets) && layout.cornerCount == loadU32(layout.offsets + 4 * layout.faceCount), "bad face offsets");
    for (uint64_t i = 0; i < layout.faceCount; ++i)
        require(loadU32(layout.offsets + 4 * i) <= loadU32(layout.offsets + 4 * i + 4), "bad face offsets");
    return layout;
}

std::vector<Vec3> parseVertices(const Layout& layout)
{
    std::vector<Vec3> vertices;
    vertices.reserve(layout.vertexCount);
    for (uint64_t i = 0; i < layout.vertexCount; ++i) {
        const unsigned char* p = layout.positions + 12 * i;
        const double x = loadF32(p), y = loadF32(p + 4), z = loadF32(p + 8);
        if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z))
            throw EngineError(ExitBadInput, "non_finite", "The mesh has invalid coordinates (NaN or infinite)");
        vertices.push_back(Vec3(x, y, z));
    }
    return vertices;
}

EngineError badIndex()
{
    return EngineError(ExitBadInput, "bad_index", "The mesh refers to vertices that do not exist");
}

}

TriMesh parseTriangles(const std::vector<unsigned char>& bytes)
{
    const Layout layout = parseLayout(bytes);
    for (uint64_t i = 0; i < layout.faceCount; ++i) {
        if (3 != loadU32(layout.offsets + 4 * i + 4) - loadU32(layout.offsets + 4 * i))
            throw EngineError(ExitBadInput, "not_triangles", "The mesh has faces that are not triangles");
    }
    TriMesh mesh;
    mesh.triangles.reserve(layout.faceCount);
    for (uint64_t i = 0; i < layout.faceCount; ++i) {
        const unsigned char* corner = layout.corners + 12 * i;
        const uint32_t a = loadU32(corner), b = loadU32(corner + 4), c = loadU32(corner + 8);
        if (a >= layout.vertexCount || b >= layout.vertexCount || c >= layout.vertexCount)
            throw badIndex();
        mesh.triangles.push_back({ a, b, c });
    }
    mesh.vertices = parseVertices(layout);
    return mesh;
}

Mesh parsePolygons(const std::vector<unsigned char>& bytes)
{
    const Layout layout = parseLayout(bytes);
    Mesh mesh;
    mesh.faces.reserve(layout.faceCount);
    for (uint64_t i = 0; i < layout.faceCount; ++i) {
        const uint32_t begin = loadU32(layout.offsets + 4 * i), end = loadU32(layout.offsets + 4 * i + 4);
        require(end - begin >= 3, "a face with fewer than three corners");
        std::vector<size_t> face(end - begin);
        for (uint32_t k = begin; k < end; ++k) {
            face[k - begin] = loadU32(layout.corners + 4 * (uint64_t)k);
            if (face[k - begin] >= layout.vertexCount)
                throw badIndex();
        }
        mesh.faces.push_back(std::move(face));
    }
    mesh.vertices = parseVertices(layout);
    return mesh;
}

std::vector<unsigned char> serialiseMesh(const Mesh& mesh)
{
    uint64_t cornerCount = 0;
    for (const auto& face : mesh.faces)
        cornerCount += face.size();

    std::vector<unsigned char> bytes;
    bytes.reserve(kHeaderSize + 12 * mesh.vertices.size() + 4 * (mesh.faces.size() + 1) + 4 * cornerCount);
    const auto u32 = [&](uint64_t value) {
        for (int shift = 0; shift < 32; shift += 8)
            bytes.push_back((unsigned char)(value >> shift));
    };
    const auto u64 = [&](uint64_t value) {
        u32(value);
        u32(value >> 32);
    };
    const auto f32 = [&](double value) {
        const float narrow = (float)value;
        uint32_t bits;
        std::memcpy(&bits, &narrow, sizeof bits);
        u32(bits);
    };

    for (char c : { 'R', 'P', 'M', 'F' })
        bytes.push_back((unsigned char)c);
    u32(1);
    u32(0);
    u32(kHeaderSize);
    u64(mesh.vertices.size());
    u64(mesh.faces.size());
    u64(cornerCount);
    bytes.resize(kHeaderSize, 0);
    for (const auto& v : mesh.vertices) {
        f32(v.x());
        f32(v.y());
        f32(v.z());
    }
    uint64_t offset = 0;
    u32(offset);
    for (const auto& face : mesh.faces)
        u32(offset += face.size());
    for (const auto& face : mesh.faces) {
        for (size_t index : face)
            u32(index);
    }
    return bytes;
}

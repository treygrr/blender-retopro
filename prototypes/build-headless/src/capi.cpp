// Plain C API for ctypes. progress callback returns nonzero to cancel.
#include <AutoRemesher/AutoRemesher>
#include <cstdint>
#include <exception>
#include <memory>
#include <vector>
#ifdef _WIN32
#define API extern "C" __declspec(dllexport)
#else
#define API extern "C" __attribute__((visibility("default")))
#endif
using AutoRemesher::Vector3;
typedef int (*rp_progress)(float, const char*);
struct rp_cancelled {};
struct rp_result { std::vector<double> v; std::vector<uint32_t> idx, size; };
static void thunk(void* tag, float f, const char* s) { if ((*(rp_progress*)tag)(f, s)) throw rp_cancelled(); }
// 0 ok, 1 cancelled, 2 failed
API int rp_remesh(const double* v, uint32_t nv, const uint32_t* tri, uint32_t nt, uint32_t quads, rp_progress cb, rp_result** out)
{
    try {
        std::vector<Vector3> vs; vs.reserve(nv);
        for (uint32_t i = 0; i < nv; ++i) vs.push_back(Vector3(v[3*i], v[3*i+1], v[3*i+2]));
        std::vector<std::vector<size_t>> ts; ts.reserve(nt);
        for (uint32_t i = 0; i < nt; ++i) { for (int k = 0; k < 3; ++k) if (tri[3*i+k] >= nv) return 2; ts.push_back({ tri[3*i], tri[3*i+1], tri[3*i+2] }); }
        AutoRemesher::AutoRemesher r(vs, ts);
        r.setTargetTriangleCount((size_t)quads * 2); r.setScaling(1.0);
        if (cb) { r.setTag(&cb); r.setProgressHandler(thunk); }
        if (!r.remesh() || r.remeshedQuads().empty()) return 2;
        std::unique_ptr<rp_result> o(new rp_result);
        for (const auto& p : r.remeshedVertices()) { o->v.push_back(p.x()); o->v.push_back(p.y()); o->v.push_back(p.z()); }
        for (const auto& q : r.remeshedQuads()) { o->size.push_back((uint32_t)q.size()); for (size_t i : q) o->idx.push_back((uint32_t)i); }
        *out = o.release();
        return 0;
    } catch (const rp_cancelled&) { return 1; } catch (...) { return 2; }
}
API uint32_t rp_counts(rp_result* r, uint32_t* faces, uint32_t* loops) { *faces = (uint32_t)r->size.size(); *loops = (uint32_t)r->idx.size(); return (uint32_t)(r->v.size() / 3); }
API const double* rp_verts(rp_result* r) { return r->v.data(); }
API const uint32_t* rp_indices(rp_result* r) { return r->idx.data(); }
API const uint32_t* rp_sizes(rp_result* r) { return r->size.data(); }
API void rp_free(rp_result* r) { delete r; }

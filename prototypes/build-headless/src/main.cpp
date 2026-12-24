// Headless AutoRemesher driver. Protocol: stdout "PROGRESS <0..1> <step>",
// "RESULT ..." ; diagnostics on stderr; exit 0 ok, 1 usage, 2 bad input,
// 3 remesh failed/empty, 4 write failed, 5 exception. Cancel = kill the process.
#include <AutoRemesher/AutoRemesher>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <memory>
#include <string>
#include <vector>
#if defined(__has_include)
#if __has_include(<oneapi/tbb/global_control.h>)
#include <oneapi/tbb/global_control.h>
#define HAVE_THREADS_OPT 1
#endif
#endif
#if defined(__APPLE__) || defined(__linux__)
#include <sys/resource.h>
#endif
using AutoRemesher::Vector3;

static bool readObj(const char* path, std::vector<Vector3>& v, std::vector<std::vector<size_t>>& t)
{
    FILE* fp = std::fopen(path, "rb");
    if (!fp) return false;
    std::string line; char buf[1 << 16];
    std::vector<size_t> poly; bool ok = true;
    while (ok && std::fgets(buf, sizeof buf, fp)) {
        const char* p = buf;
        if (p[0] == 'v' && (p[1] == ' ' || p[1] == '\t')) {
            char* e; double c[3];
            p += 2;
            for (double& x : c) { x = std::strtod(p, &e); if (e == p || !std::isfinite(x)) { ok = false; } p = e; }
            v.push_back(Vector3(c[0], c[1], c[2]));
        } else if (p[0] == 'f' && (p[1] == ' ' || p[1] == '\t')) {
            poly.clear(); p += 2;
            for (;;) {
                char* e; long long i = std::strtoll(p, &e, 10);
                if (e == p) break;
                if (i < 0) i += (long long)v.size() + 1;
                if (i < 1 || (size_t)i > v.size()) { ok = false; break; }
                poly.push_back((size_t)i - 1);
                p = e; while (*p && *p != ' ' && *p != '\t' && *p != '\n' && *p != '\r') ++p;
            }
            for (size_t i = 2; i < poly.size(); ++i) t.push_back({ poly[0], poly[i - 1], poly[i] });
        }
    }
    std::fclose(fp);
    return ok;
}

static void onProgress(void*, float f, const char* s)
{
    std::printf("PROGRESS %.3f %s\n", f, s ? s : ""); std::fflush(stdout);
}

int main(int argc, char** argv)
{
    const char *in = nullptr, *out = nullptr;
    double quads = 5000, scaling = 1, sharp = 90, smooth = 0, adapt = 1, aniso = 1, threads = 0;
    for (int i = 1; i < argc; ++i) {
        const std::string a = argv[i];
        auto num = [&](double& d) { if (i + 1 < argc) d = std::atof(argv[++i]); };
        if (a == "--quads") num(quads);
        else if (a == "--edge-scaling") num(scaling);
        else if (a == "--sharp-edge") num(sharp);
        else if (a == "--smooth-normal") num(smooth);
        else if (a == "--adaptivity") num(adapt);
        else if (a == "--anisotropy") num(aniso);
        else if (a == "--threads") num(threads);
        else if (!in) in = argv[i];
        else if (!out) out = argv[i];
    }
    if (!in || !out || quads < 1) {
        std::fprintf(stderr, "usage: retopro-engine in.obj out.obj --quads N [--edge-scaling s --sharp-edge deg --smooth-normal deg --adaptivity a --anisotropy a]\n");
        return 1;
    }
#ifdef __APPLE__
    setenv("VECLIB_MAXIMUM_THREADS", "1", 0);   // multithreaded Accelerate makes results vary run to run
#endif
    auto now = [] { return std::chrono::steady_clock::now(); };
    auto sec = [](std::chrono::steady_clock::duration d) { return std::chrono::duration<double>(d).count(); };
#ifdef HAVE_THREADS_OPT
    std::unique_ptr<tbb::global_control> gc;
    if (threads >= 1) gc.reset(new tbb::global_control(tbb::global_control::max_allowed_parallelism, (size_t)threads));
#endif
    try {
        std::vector<Vector3> v; std::vector<std::vector<size_t>> t;
        auto t0 = now();
        if (!readObj(in, v, t) || t.empty()) { std::fprintf(stderr, "ERROR cannot read %s\n", in); return 2; }
        auto t1 = now();
        AutoRemesher::AutoRemesher r(v, t);
        r.setTargetTriangleCount((size_t)quads * 2);   // same mapping as the GUI (mainwindow.cpp:1078)
        r.setScaling(scaling); r.setSharpEdgeDegrees(sharp); r.setSmoothNormalDegrees(smooth);
        r.setGradientAdaptivity(adapt); r.setAnisotropy(aniso);
        r.setModelType(AutoRemesher::ModelType::Organic);
        r.setProgressHandler(onProgress);
        if (!r.remesh() || r.remeshedQuads().empty()) { std::fprintf(stderr, "ERROR remesh produced nothing\n"); return 3; }
        auto t2 = now();
        const std::string tmp = std::string(out) + ".part";
        FILE* fp = std::fopen(tmp.c_str(), "wb");
        if (!fp) return 4;
        for (const auto& p : r.remeshedVertices()) std::fprintf(fp, "v %.9g %.9g %.9g\n", p.x(), p.y(), p.z());
        for (const auto& q : r.remeshedQuads()) { std::fputc('f', fp); for (size_t i : q) std::fprintf(fp, " %zu", i + 1); std::fputc('\n', fp); }
        if (std::ferror(fp) | std::fclose(fp)) return 4;
        std::remove(out);
        if (std::rename(tmp.c_str(), out)) return 4;
        double peak = 0;
#if defined(__APPLE__) || defined(__linux__)
        rusage u; getrusage(RUSAGE_SELF, &u); peak = u.ru_maxrss / (1024. * 1024.);
#ifdef __linux__
        peak *= 1024.;
#endif
#endif
        std::printf("RESULT in_tris=%zu out_verts=%zu out_faces=%zu read_s=%.2f remesh_s=%.2f write_s=%.2f peak_mb=%.0f\n",
            t.size(), r.remeshedVertices().size(), r.remeshedQuads().size(), sec(t1 - t0), sec(t2 - t1), sec(now() - t2), peak);
    } catch (const std::exception& e) { std::fprintf(stderr, "ERROR %s\n", e.what()); return 5; }
    return 0;
}

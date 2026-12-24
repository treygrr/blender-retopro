p='/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance/guides_src/guides.cpp'
s=open(p).read()
a='''    // Uniform resampling; the tangent is a central difference over +-window samples.
    void resampleStroke(const GuideStroke& s, double spacing, long window, std::vector<Vector3>* P, std::vector<Vector3>* T)
    {
        std::vector<Vector3> in = s.points;'''
b='''    void resampleStroke(const GuideStroke& s, double spacing, long window, std::vector<Vector3>* P, std::vector<Vector3>* T);

    // Pen jitter is far below the quad size but dominates the tangent, so low-pass the
    // stroke at about .7 quad edges: resample at h/4, binomial filter, twice.
    GuideStroke denoise(const GuideStroke& s, double h)
    {
        GuideStroke out = s;
        for (int round = 0; round < 2; ++round) {
            std::vector<Vector3> P, T;
            resampleStroke(out, .25 * h, 1, &P, &T);
            const long N = (long)P.size();
            if (N < 5)
                return out;
            for (int k = 0; k < 16; ++k) {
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
        std::vector<Vector3> in = s.points;'''
assert s.count(a)==1; s=s.replace(a,b)
for x in ('resampleStroke(s, .5 * h, 1, &P, &T);','resampleStroke(s, .1 * h, 1, &P, &T);'):
    assert s.count(x)==1; s=s.replace(x,x.replace('(s,','(settingsSmooth ? denoise(s, h) : s,'))
x='resampleStroke(s, .1 * mesh.averageEdgeLength(), 5, &P, &T);'; assert s.count(x)==1; s=s.replace(x,x.replace('(s,','(settingsSmooth ? denoise(s, mesh.averageEdgeLength()) : s,'))
s=s.replace('std::map<std::string, std::vector<Vector3>>* debugFields = nullptr;','std::map<std::string, std::vector<Vector3>>* debugFields = nullptr;\nbool settingsSmooth = true;')
open(p,'w').write(s)
h='/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance/guides_src/guides.h'
s=open(h).read(); s=s.replace('extern std::map<std::string','extern bool settingsSmooth; // experiment switch\nextern std::map<std::string'); open(h,'w').write(s)
d='/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance/driver.cpp'
s=open(d).read(); s=s.replace('else if(k=="conf")','else if(k=="smooth")AR::settingsSmooth=v; else if(k=="conf")'); open(d,'w').write(s)
m='/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance/sweep.py'
s=open(m).read(); s=s.replace('useguide=True,rad=None):','useguide=True,rad=None,ref=None):').replace("r=measure.run(out,sf,rad)","r=measure.run(out,W+'scenes/%s.strokes'%ref if ref else sf,rad)"); open(m,'w').write(s)

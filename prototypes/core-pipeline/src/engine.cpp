// Prototype headless engine around the UNPATCHED AutoRemesher core.
#include <AutoRemesher/AutoRemesher>
#include <axisalignedboundingboxtree.h>
#include <chrono>
#include <cmath>
#include <csignal>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <iostream>
#include <map>
#include <set>
#include <string>
#include <unistd.h>
using V3 = AutoRemesher::Vector3;
enum { OK=0, EMPTY_RESULT=1, USAGE=2, BAD_INPUT=3, IO_ERR=4, PARTIAL=5, INTERNAL=6, CANCELLED=7 };
struct Cancel {};
static volatile sig_atomic_t g_stop=0; static void onTerm(int){ g_stop=1; }
struct Mesh { std::vector<V3> v; std::vector<std::vector<size_t>> f; };
static std::string esc(const std::string&s){std::string o;for(char c:s){if(c=='"'||c=='\\')o+='\\';o+=(c=='\n')?' ':c;}return o;}
static int fail(int code,const char*name,const std::string&m){ printf("{\"event\":\"error\",\"code\":\"%s\",\"exit\":%d,\"message\":\"%s\"}\n",name,code,esc(m).c_str()); fflush(stdout); return code; }
struct Hdr { char magic[4]; uint32_t version, flags, reserved; uint64_t nv, nf, nc; };
static bool readRpm(const char*p,Mesh&m,std::string&err){
  FILE*fp=fopen(p,"rb"); if(!fp){err="cannot open";return false;} Hdr h; 
  if(fread(&h,sizeof h,1,fp)!=1||memcmp(h.magic,"RPM1",4)||h.version!=1){err="bad header";fclose(fp);return false;}
  fseeko(fp,0,SEEK_END); uint64_t sz=ftello(fp), need=sizeof h+h.nv*12+(h.nf+1)*4+h.nc*4; if(h.nv>1u<<31||h.nf>1u<<31||h.nc>4ull<<31||sz<need){err="truncated file";fclose(fp);return false;} fseeko(fp,sizeof h,SEEK_SET);
  std::vector<float> co(h.nv*3); std::vector<uint32_t> off(h.nf+1),cv(h.nc);
  bool ok=fread(co.data(),4,co.size(),fp)==co.size()&&fread(off.data(),4,off.size(),fp)==off.size()&&fread(cv.data(),4,cv.size(),fp)==cv.size(); fclose(fp); if(!ok){err="short read";return false;}
  m.v.resize(h.nv); for(size_t i=0;i<h.nv;++i) m.v[i]=V3(co[3*i],co[3*i+1],co[3*i+2]);
  for(size_t i=0;i<h.nf;++i){ if(off[i]>off[i+1]||off[i+1]>h.nc){err="bad offsets";return false;} for(uint32_t k=off[i]+1;k+1<off[i+1];++k) m.f.push_back({cv[off[i]],cv[k],cv[k+1]}); }
  return true; }
static bool writeRpm(const char*p,const std::vector<V3>&v,const std::vector<std::vector<size_t>>&f){
  std::string tmp=std::string(p)+".part"; FILE*fp=fopen(tmp.c_str(),"wb"); if(!fp)return false; Hdr h{{'R','P','M','1'},1,0,0,v.size(),f.size(),0}; std::vector<uint32_t>off{0},cv; for(auto&x:f){for(size_t i:x)cv.push_back((uint32_t)i);off.push_back((uint32_t)cv.size());} h.nc=cv.size(); std::vector<float>co; for(auto&x:v){co.push_back(x.x());co.push_back(x.y());co.push_back(x.z());}
  bool ok=fwrite(&h,sizeof h,1,fp)==1&&fwrite(co.data(),4,co.size(),fp)==co.size()&&fwrite(off.data(),4,off.size(),fp)==off.size()&&fwrite(cv.data(),4,cv.size(),fp)==cv.size(); ok=!fclose(fp)&&ok; return ok&&!rename(tmp.c_str(),p); }
static V3 closestTri(const V3&p,const V3&a,const V3&b,const V3&c){ // Ericson
  auto D=[](const V3&x,const V3&y){return V3::dotProduct(x,y);}; V3 ab=b-a,ac=c-a,ap=p-a; double d1=D(ab,ap),d2=D(ac,ap); if(d1<=0&&d2<=0)return a; V3 bp=p-b; double d3=D(ab,bp),d4=D(ac,bp); if(d3>=0&&d4<=d3)return b; double vc=d1*d4-d3*d2; if(vc<=0&&d1>=0&&d3<=0)return a+ab*(d1/(d1-d3)); V3 cp=p-c; double d5=D(ab,cp),d6=D(ac,cp); if(d6>=0&&d5<=d6)return c; double vb=d5*d2-d1*d6; if(vb<=0&&d2>=0&&d6<=0)return a+ac*(d2/(d2-d6)); double va=d3*d6-d5*d4; if(va<=0&&(d4-d3)>=0&&(d5-d6)>=0)return b+(c-b)*((d4-d3)/((d4-d3)+(d5-d6))); double q=1/(va+vb+vc); return a+ab*(vb*q)+ac*(vc*q); }
#include <AutoRemesher/MeshSeparator>
static double areaOf(const std::vector<V3>&v,const std::vector<std::vector<size_t>>&f){double s=0;for(auto&x:f)for(size_t k=1;k+1<x.size();++k)s+=V3::area(v[x[0]],v[x[k]],v[x[k+1]]);return s;}
static size_t comps(const std::vector<std::vector<size_t>>&f){std::vector<std::vector<std::vector<size_t>>> r;AutoRemesher::MeshSeparator::splitToIslands(f,r);return r.size();}
static auto T0=std::chrono::steady_clock::now(); static double secs(){return std::chrono::duration<double>(std::chrono::steady_clock::now()-T0).count();}
static void prog(void*,float f,const char*s){ if(g_stop) throw Cancel(); printf("{\"event\":\"progress\",\"fraction\":%.4f,\"stage\":\"%s\"}\n",f,s?esc(s).c_str():""); fflush(stdout); }
int main(int c,char**a){ signal(SIGTERM,onTerm); signal(SIGINT,onTerm);
  std::map<std::string,std::string> o; for(int i=1;i+1<c;i+=2){ if(strncmp(a[i],"--",2)) return fail(USAGE,"usage",a[i]); o[a[i]+2]=a[i+1]; } if(c%2==0||!o.count("in")||!o.count("out")) return fail(USAGE,"usage","need --in F --out F");
  auto num=[&](const char*k,double d){return o.count(k)?atof(o[k].c_str()):d;}; bool validate=num("validate",1)!=0;
  Mesh m; std::string err; if(!readRpm(o["in"].c_str(),m,err)) return fail(IO_ERR,"read_failed",err);
  if(validate){ for(auto&x:m.v) if(!std::isfinite(x.x())||!std::isfinite(x.y())||!std::isfinite(x.z())) return fail(BAD_INPUT,"non_finite","vertex with NaN/Inf"); for(auto&t:m.f) for(size_t i:t) if(i>=m.v.size()) return fail(BAD_INPUT,"bad_index","corner index out of range"); }
  printf("{\"event\":\"start\",\"protocol\":1,\"triangles\":%zu,\"pid\":%d,\"read_s\":%.3f}\n",m.f.size(),getpid(),secs()); fflush(stdout);
  try { AutoRemesher::AutoRemesher r(m.v,m.f); r.setTargetTriangleCount((size_t)(2*num("quads",5000))); r.setScaling(num("scaling",1)); r.setGradientAdaptivity(num("adaptivity",1)); r.setAnisotropy(num("anisotropy",1)); r.setSharpEdgeDegrees(num("sharp",90)); r.setSmoothNormalDegrees(num("smooth",0)); r.setProgressHandler(prog);
    double t=secs(); bool ok=r.remesh(); double el=secs()-t; if(!ok) return fail(BAD_INPUT,"rejected","core remesh() returned false");
    auto&q=r.remeshedQuads(); auto&rv=r.remeshedVertices(); size_t n3=0,n4=0,nn=0; std::map<std::pair<size_t,size_t>,int> e; for(auto&f:q){ (f.size()==4?n4:f.size()==3?n3:nn)++; for(size_t i=0;i<f.size();++i){size_t x=f[i],y=f[(i+1)%f.size()]; e[{std::min(x,y),std::max(x,y)}]++;} } size_t bd=0,nm=0; for(auto&x:e){bd+=x.second==1;nm+=x.second>2;} std::map<size_t,int> val; for(auto&x:e){val[x.first.first]++;val[x.first.second]++;} size_t irr=0; for(auto&x:val) irr+=x.second!=4;
    size_t isoT=r.isotropicTriangles().size(), uvT=r.isotropicTriangleUvs().size();
    if(num("project",0)>0){ // guide projection test: sample input face centroids and verts, look up on the working mesh
      auto&iv=r.isotropicVertices(); auto&it=r.isotropicTriangles(); std::vector<AxisAlignedBoudingBox> bx(it.size()); AxisAlignedBoudingBox g; std::vector<size_t> id; double tb=secs(); for(size_t i=0;i<it.size();++i){for(size_t k:it[i]){::Vector3 p(iv[k].x(),iv[k].y(),iv[k].z()); bx[i].update(p); g.update(p);} bx[i].updateCenter(); id.push_back(i);} g.updateCenter(); AxisAlignedBoudingBoxTree tree(&bx,id,g); double tBuild=secs()-tb; double h=0; for(auto&f:it)h+=(iv[f[0]]-iv[f[1]]).length(); h/=std::max<size_t>(1,it.size());
      size_t N=(size_t)num("project",0), miss=0,flip=0; double sum=0,mx=0; tb=secs(); for(size_t s=0;s<N;++s){auto&f=m.f[(s*7919)%m.f.size()]; V3 p=(m.v[f[0]]+m.v[f[1]]+m.v[f[2]])/3.0, pn=V3::normal(m.v[f[0]],m.v[f[1]],m.v[f[2]]); double best=1e300; size_t bi=0; for(double rad=h;rad<=64*h&&best>1e299;rad*=2){ std::vector<AxisAlignedBoudingBox> qb(1); qb[0].update(::Vector3(p.x()-rad,p.y()-rad,p.z()-rad)); qb[0].update(::Vector3(p.x()+rad,p.y()+rad,p.z()+rad)); qb[0].updateCenter(); AxisAlignedBoudingBoxTree qt(&qb,{0},qb[0]); std::vector<std::pair<size_t,size_t>> pr; tree.test(tree.root(),qt.root(),&qb,&pr); for(auto&x:pr){auto&t3=it[x.first]; double d=(closestTri(p,iv[t3[0]],iv[t3[1]],iv[t3[2]])-p).length(); if(d<best){best=d;bi=x.first;}} } if(best>1e299){++miss;continue;} auto&t3=it[bi]; if(V3::dotProduct(V3::normal(iv[t3[0]],iv[t3[1]],iv[t3[2]]),pn)<0)++flip; sum+=best; mx=std::max(mx,best);} double tq=secs()-tb;
      printf("{\"event\":\"projection\",\"samples\":%zu,\"miss\":%zu,\"mean_dist_over_h\":%.4f,\"max_dist_over_h\":%.4f,\"opposite_normal\":%zu,\"build_ms\":%.2f,\"query_us_each\":%.2f}\n",N,miss,sum/N/h,mx/h,flip,1e3*tBuild,1e6*tq/N); }
    printf("{\"event\":\"result\",\"vertices\":%zu,\"quads\":%zu,\"tris\":%zu,\"ngons\":%zu,\"boundary_edges\":%zu,\"nonmanifold_edges\":%zu,\"irregular\":%zu,\"iso_tris\":%zu,\"param_tris\":%zu,\"decimated\":%s,\"islands_in\":%zu,\"islands_out\":%zu,\"area_ratio\":%.4f,\"seconds\":%.3f}\n",rv.size(),n4,n3,nn,bd,nm,irr,isoT,uvT,r.decimated()?"true":"false",comps(m.f),comps(q),areaOf(rv,q)/areaOf(m.v,m.f),el); fflush(stdout);
    if(num("report",0)) for(auto&l:r.phaseReport()) printf("# %s\n",l.c_str());
    if(q.empty()) return fail(EMPTY_RESULT,"empty_result","core produced no faces");
    if(!writeRpm(o["out"].c_str(),rv,q)) return fail(IO_ERR,"write_failed",o["out"]);
    if(uvT<isoT){ printf("{\"event\":\"warning\",\"code\":\"partial\",\"message\":\"%zu of %zu working triangles were not parameterized\"}\n",isoT-uvT,isoT); return PARTIAL; }
    return OK; }
  catch(const Cancel&){ return fail(CANCELLED,"cancelled","stopped by signal"); } catch(const std::exception&e){ return g_stop?fail(CANCELLED,"cancelled",e.what()):fail(INTERNAL,"exception",e.what()); } }

#include <AutoRemesher/AutoRemesher>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <string>
#include <vector>
namespace AR=AutoRemesher; typedef std::vector<AR::Vector3> VV; typedef std::vector<std::vector<size_t>> FF;
static bool loadObj(const char* fn,VV& V,FF& F){
  FILE* fp=fopen(fn,"r"); if(!fp) return false; char line[4096];
  while(fgets(line,sizeof line,fp)){ if(line[0]=='v'&&line[1]==' '){double x,y,z;sscanf(line+2,"%lf %lf %lf",&x,&y,&z);V.push_back({x,y,z});}
    else if(line[0]=='f'&&line[1]==' '){std::vector<size_t> p;char* s=strtok(line+2," \t\r\n");while(s){p.push_back((size_t)atoll(s)-1);s=strtok(nullptr," \t\r\n");}
      for(size_t i=1;i+1<p.size();++i)F.push_back({p[0],p[i],p[i+1]});}}
  fclose(fp);return true;}
static void saveObj(const std::string& fn,const VV& V,const FF& F){
  FILE* fp=fopen(fn.c_str(),"w");for(auto&v:V)fprintf(fp,"v %.9g %.9g %.9g\n",v.x(),v.y(),v.z());for(auto&f:F){fprintf(fp,"f");for(auto i:f)fprintf(fp," %zu",i+1);fprintf(fp,"\n");}fclose(fp);}
int main(int c,char**a){ // in.obj strokes|- outprefix key=val...
  VV V;FF F; if(c<4||!loadObj(a[1],V,F))return 2;
  AR::GuideSettings gs; double quads=2000,adapt=0,aniso=0,sharp=60,weight=-1,radius=-1; double sz[5]={0,0,0,0,1}; bool sizing=false;
  for(int i=4;i<c;++i){ std::string s=a[i]; size_t e=s.find('='); std::string k=s.substr(0,e); double v=atof(s.c_str()+e+1);
    if(k=="quads")quads=v; else if(k=="adapt")adapt=v; else if(k=="aniso")aniso=v; else if(k=="sharp")sharp=v; else if(k=="weight")weight=v; else if(k=="radius")radius=v;
    else if(k=="hard")gs.hardFactor=v; else if(k=="damp")gs.dampCurvature=v; else if(k=="freeze")gs.freezeSimplifier=v; else if(k=="anchor")gs.anchorCurl=v; else if(k=="boost")gs.coverBoost=v;
    else if(k=="mode")gs.loopMode=(int)v; else if(k=="loopw")gs.loopWeight=v; else if(k=="curve")gs.curveSmoothing=v; else if(k=="smooth")AR::settingsSmooth=v; else if(k=="conf")gs.conformalField=v;
    else if(k=="sizing"){ sscanf(s.c_str()+e+1,"%lf,%lf,%lf,%lf,%lf",sz,sz+1,sz+2,sz+3,sz+4); sizing=true; } else {fprintf(stderr,"bad key %s\n",k.c_str());return 3;} }
  std::vector<AR::GuideStroke> G; if(strcmp(a[2],"-")){ FILE* fp=fopen(a[2],"r"); char kind[32]; double w,r;int cl,n;
    while(fscanf(fp," S %31s %lf %lf %d %d",kind,&w,&r,&cl,&n)==5){ AR::GuideStroke g; g.kind=strcmp(kind,"loop")?AR::GuideStroke::Flow:AR::GuideStroke::Loop; g.weight=weight>=0?weight:w; g.radius=radius>=0?radius:r; g.closed=cl;
      for(int i=0;i<n;++i){double x,y,z; if(fscanf(fp,"%lf %lf %lf",&x,&y,&z)!=3)return 4; g.points.push_back({x,y,z});} G.push_back(g);} fclose(fp);}
  if(sizing){ AR::Vector3 o(sz[0],sz[1],sz[2]); double R=sz[3],m=sz[4]; gs.sizing=[=](const AR::Vector3& p){ double t=(p-o).length()/R; t=(t-.8)/.4; t=t<0?0:t>1?1:t; t=t*t*(3-2*t); return std::exp(std::log(m)*(1-t)); }; }
  std::map<std::string,VV> dbg; AR::debugFields=&dbg;
  AR::AutoRemesher r(V,F); r.setTargetTriangleCount((size_t)(2*quads)); r.setScaling(1.0); r.setGradientAdaptivity(adapt); r.setAnisotropy(aniso); r.setSharpEdgeDegrees(sharp); r.setGuides(G,gs);
  bool ok=r.remesh(); std::string p=a[3];
  saveObj(p+"_quad.obj",r.remeshedVertices(),r.remeshedQuads()); saveObj(p+"_iso.obj",r.isotropicVertices(),r.isotropicTriangles());
  { FILE* fp=fopen((p+"_uv.txt").c_str(),"w"); for(auto&t:r.isotropicTriangleUvs()){for(auto&u:t)fprintf(fp,"%.9g %.9g ",u.x(),u.y());fprintf(fp,"\n");} fclose(fp);}
  for(auto&d:dbg){ FILE* fp=fopen((p+"_field_"+d.first+".txt").c_str(),"w"); for(auto&v:d.second)fprintf(fp,"%.9g %.9g %.9g\n",v.x(),v.y(),v.z()); fclose(fp);}
  size_t q=0;for(auto&f:r.remeshedQuads())q+=f.size()==4; printf("ok=%d iso_tris=%zu faces=%zu quads=%zu singular=%zu\n",ok,r.isotropicTriangles().size(),r.remeshedQuads().size(),q,r.isotropicSingularVertices().size());
  return ok?0:1; }

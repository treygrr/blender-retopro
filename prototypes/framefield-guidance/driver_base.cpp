#include <AutoRemesher/AutoRemesher>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <string>
#include <vector>
namespace AR=AutoRemesher;
static bool loadObj(const char* fn,std::vector<AR::Vector3>& V,std::vector<std::vector<size_t>>& F){
  FILE* fp=fopen(fn,"r"); if(!fp) return false; char line[4096];
  while(fgets(line,sizeof line,fp)){ if(line[0]=='v'&&line[1]==' '){double x,y,z;sscanf(line+2,"%lf %lf %lf",&x,&y,&z);V.push_back({x,y,z});}
    else if(line[0]=='f'&&line[1]==' '){std::vector<size_t> p;char* s=strtok(line+2," \t\r\n");while(s){p.push_back((size_t)atoll(s)-1);s=strtok(nullptr," \t\r\n");}
      for(size_t i=1;i+1<p.size();++i)F.push_back({p[0],p[i],p[i+1]});}}
  fclose(fp);return true;}
static void saveObj(const std::string& fn,const std::vector<AR::Vector3>& V,const std::vector<std::vector<size_t>>& F){
  FILE* fp=fopen(fn.c_str(),"w");for(auto&v:V)fprintf(fp,"v %.9g %.9g %.9g\n",v.x(),v.y(),v.z());for(auto&f:F){fprintf(fp,"f");for(auto i:f)fprintf(fp," %zu",i+1);fprintf(fp,"\n");}fclose(fp);}
int main(int c,char**a){ // in.obj outprefix quads adapt aniso sharp
  std::vector<AR::Vector3> V;std::vector<std::vector<size_t>> F; if(!loadObj(a[1],V,F))return 2;
  AR::AutoRemesher r(V,F); r.setTargetTriangleCount(2*atoi(a[3])); r.setScaling(1.0);
  r.setGradientAdaptivity(atof(a[4])); r.setAnisotropy(atof(a[5])); r.setSharpEdgeDegrees(atof(a[6]));
  bool ok=r.remesh(); std::string p=a[2];
  saveObj(p+"_quad.obj",r.remeshedVertices(),r.remeshedQuads()); saveObj(p+"_iso.obj",r.isotropicVertices(),r.isotropicTriangles());
  size_t q=0;for(auto&f:r.remeshedQuads())q+=f.size()==4; printf("ok=%d in_tris=%zu iso_tris=%zu faces=%zu quads=%zu singular=%zu\n",ok,F.size(),r.isotropicTriangles().size(),r.remeshedQuads().size(),q,r.isotropicSingularVertices().size());
  return ok?0:1; }

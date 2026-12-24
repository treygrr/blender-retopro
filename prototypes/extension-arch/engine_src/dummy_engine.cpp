// Stand-in for the forked AutoRemesher CLI: same I/O contract, no remeshing.
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <cstdlib>
#include <string>
#include <vector>
#include <thread>
#include <chrono>
static const char MAGIC[8]={'R','P','M','E','S','H','0','1'};
struct M{std::vector<float>v;std::vector<int32_t>c,o;};
static bool rd(const char*p,M&m){FILE*f=fopen(p,"rb");if(!f)return false;char g[8];uint32_t h[4];
 bool ok=fread(g,1,8,f)==8&&!memcmp(g,MAGIC,8)&&fread(h,4,4,f)==4;
 if(ok){m.v.resize(size_t(h[0])*3);m.c.resize(h[1]);m.o.resize(size_t(h[2])+1);
  ok=fread(m.v.data(),4,m.v.size(),f)==m.v.size()&&fread(m.c.data(),4,m.c.size(),f)==m.c.size()&&fread(m.o.data(),4,m.o.size(),f)==m.o.size();}
 fclose(f);return ok;}
static bool wr(const char*p,const M&m){FILE*f=fopen(p,"wb");if(!f)return false;uint32_t h[4]={uint32_t(m.v.size()/3),uint32_t(m.c.size()),uint32_t(m.o.size()-1),0};
 fwrite(MAGIC,1,8,f);fwrite(h,4,4,f);fwrite(m.v.data(),4,m.v.size(),f);fwrite(m.c.data(),4,m.c.size(),f);fwrite(m.o.data(),4,m.o.size(),f);return fclose(f)==0;}
static void ev(const char*k,double p,const char*msg){printf("{\"event\":\"%s\",\"progress\":%.4f,\"message\":\"%s\"}\n",k,p,msg);fflush(stdout);}
int main(int c,char**a){std::string in,out,fail;int steps=10,ms=20;
 for(int i=1;i+1<c;i+=2){std::string k=a[i];if(k=="--input")in=a[i+1];else if(k=="--output")out=a[i+1];else if(k=="--steps")steps=atoi(a[i+1]);else if(k=="--step-ms")ms=atoi(a[i+1]);else if(k=="--fail")fail=a[i+1];}
 M m;ev("progress",0,"Loading");if(!rd(in.c_str(),m)){ev("error",0,"Cannot read input mesh");return 2;}
 for(int i=1;i<=steps;i++){std::this_thread::sleep_for(std::chrono::milliseconds(ms));ev("progress",double(i)/steps,"Solving field");
  if(fail=="error"&&i==steps/2){ev("error",0,"Parameterization failed");return 3;}
  if(fail=="crash"&&i==steps/2){fprintf(stderr,"about to crash\n");fflush(stderr);abort();}}
 if(!wr(out.c_str(),m)){ev("error",0,"Cannot write output");return 4;}
 ev("done",1,"OK");return 0;}

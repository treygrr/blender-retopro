#pragma once
#include "blocked_range.h"
#include <dispatch/dispatch.h>
#include <algorithm>
namespace tbb { template<class T,class F> void parallel_for(const blocked_range<T>& r,const F& f){
  T n=r.end()-r.begin(); if(n<=0||r.end()<=r.begin()) return; size_t chunks=std::min<size_t>(32,(size_t)n);
  if((size_t)n<256){ for(size_t i=0;i<1;++i) f(r); return; }
  dispatch_apply(chunks,dispatch_get_global_queue(QOS_CLASS_USER_INITIATED,0),^(size_t k){ T b=r.begin()+n*k/chunks,e=r.begin()+n*(k+1)/chunks; if(b<e) f(blocked_range<T>(b,e)); }); } }

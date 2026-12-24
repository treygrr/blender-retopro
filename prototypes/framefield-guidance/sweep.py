import subprocess,sys,os; sys.path.insert(0,'/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance')
import measure
W='/private/tmp/claude-501/s/798345119775/scratchpad/work/framefield-guidance/'
COL=['edge','edge90','frame','simplified','curl','uvgrad','faces','nonquad','irr','sing','open','nonman','sj05','ar95','on_stroke','loopdist','loopdist95']
def go(tag,scene,args,strokefile=None,useguide=True,rad=None,ref=None):
    sf=W+'scenes/%s.strokes'%(strokefile or scene); out=W+'out/'+tag
    p=subprocess.run([W+'ar_proto',W+'scenes/%s.obj'%scene,sf if useguide else '-',out]+args,capture_output=True,text=True)
    if p.returncode: print(tag,'FAILED',p.returncode,p.stderr[-300:]); return None
    r=measure.run(out,W+'scenes/%s.strokes'%ref if ref else sf,rad); r['sing']=int(p.stdout.split('singular=')[1]); print('%-34s'%tag+' '.join(('%8.2f' if isinstance(r.get(k),float) else '%8s')%(r.get(k,'-')) for k in COL),flush=True); return r
def head(): print('%-34s'%''+' '.join('%8s'%c[:8] for c in COL))

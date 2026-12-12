import os,pathlib,subprocess,hashlib,urllib.request,sys,tempfile
base=pathlib.Path('/opt/notice-slack')
base.mkdir(mode=0o755,exist_ok=True)
assert base.resolve()==base and base.stat().st_uid==0
os.umask(0o022)
venv=base/'venv'
if not venv.exists():
 subprocess.run([sys.executable,'-I','-m','venv','--without-pip',str(venv)],check=True)
with tempfile.TemporaryDirectory() as t:
 wheel=pathlib.Path(t)/'pip-26.3.1-py3-none-any.whl'
 urllib.request.urlretrieve('https://files.pythonhosted.org/packages/81/58/267b69da183283de67d6f1567dca30b7725f556a5a96451a096e426097e4/pip-26.3.1-py3-none-any.whl',wheel)
 assert hashlib.sha256(wheel.read_bytes()).hexdigest()=='5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb'
 cmd=[str(venv/'bin/python'),'-I','-c','import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module("pip",run_name="__main__")',str(wheel),'--isolated','--disable-pip-version-check']
 subprocess.run(cmd+['install','--no-cache-dir','--only-binary=:all:','-q','langgraph==1.2.25','langgraph-checkpoint-sqlite==3.1.3','langsmith==0.16.6','websockets==15.0.1'],check=True,timeout=185)
 subprocess.run(cmd+['check'],check=True)
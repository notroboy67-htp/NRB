#!/usr/bin/env python3
"""NRB Proot runtime adapter.

Runs Linux root filesystems with PRoot on the local host. PRoot is not a VM,
network namespace, or security boundary. CPU/RAM/disk values are metadata only.
"""
from __future__ import annotations
import asyncio, copy, json, os, platform, posixpath, re, shlex, shutil
import signal, socket, subprocess, tarfile, time, urllib.request
from pathlib import Path

BASE = Path(__file__).resolve().parent
VPS_DIR = Path(os.getenv('NRB_PROOT_VPS_DIR', str(BASE / 'vps_data'))).resolve()
DOWNLOAD_DIR = Path(os.getenv('NRB_PROOT_DOWNLOAD_DIR', str(BASE / 'downloads'))).resolve()
BIN_DIR = Path(os.getenv('NRB_PROOT_BIN_DIR', str(BASE / 'bin'))).resolve()
PROOT = Path(os.getenv('NRB_PROOT_BINARY', str(BIN_DIR / 'proot'))).resolve()
PROOT_URL = 'https://proot.gitlab.io/proot/bin/proot'
DEFAULT_RESOLV = 'nameserver 1.1.1.1\nnameserver 8.8.8.8\nnameserver 8.8.4.4\n'
OS_IMAGES = {
    'ubuntu:24.04': ('ubuntu-24.04', 'https://cloud-images.ubuntu.com/releases/server/server/24.04/release/ubuntu-24.04-server-cloudimg-amd64-root.tar.xz', 'xz'),
    'ubuntu:22.04': ('ubuntu-22.04', 'https://cloud-images.ubuntu.com/releases/releases/22.04/release/ubuntu-22.04-server-cloudimg-amd64-root.tar.xz', 'xz'),
    'images:debian/12': ('debian-12', 'https://github.com/debuerreotype/docker-debian-artifacts/raw/dist-amd64/bookworm/rootfs.tar.xz', 'xz'),
    'images:debian/13': ('debian-13', 'https://github.com/debuerreotype/docker-debian-artifacts/raw/dist-amd64/trixie/rootfs.tar.xz', 'xz'),
    'alpine:latest': ('alpine', 'https://dl-cdn.alpinelinux.org/alpine/latest-stable/releases/x86_64/alpine-minirootfs-latest-x86_64.tar.gz', 'gz'),
}

class ProotRuntime:
    @staticmethod
    def _valid_name(name):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,62}', str(name or '')):
            raise ValueError('Invalid VPS name')
        return str(name)

    @classmethod
    def _ensure_proot(cls):
        VPS_DIR.mkdir(parents=True, exist_ok=True); DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True); BIN_DIR.mkdir(parents=True, exist_ok=True)
        if shutil.which('proot'):
            return shutil.which('proot')
        if platform.machine().lower() not in ('x86_64', 'amd64'):
            raise RuntimeError('Bundled PRoot installer currently supports x86_64 hosts only.')
        if not PROOT.exists():
            tmp = PROOT.with_suffix('.part')
            req = urllib.request.Request(PROOT_URL, headers={'User-Agent':'NRB-Proot/1.0'})
            with urllib.request.urlopen(req, timeout=60) as r, tmp.open('wb') as out:
                shutil.copyfileobj(r, out)
            if not tmp.exists() or tmp.stat().st_size < 10000:
                tmp.unlink(missing_ok=True); raise RuntimeError('PRoot download was empty or invalid')
            tmp.replace(PROOT); PROOT.chmod(0o755)
        p = subprocess.run([str(PROOT), '--version'], capture_output=True, text=True, timeout=15, env={**os.environ,'PROOT_NO_SECCOMP':'1'})
        if p.returncode:
            raise RuntimeError('PRoot binary failed verification: ' + (p.stderr or p.stdout)[-500:])
        return str(PROOT)

    @staticmethod
    def _download(url, path):
        tmp = path.with_suffix(path.suffix + '.part')
        req = urllib.request.Request(url, headers={'User-Agent':'NRB-Proot/1.0'})
        try:
            with urllib.request.urlopen(req, timeout=180) as r, tmp.open('wb') as out:
                shutil.copyfileobj(r, out, length=1024*1024)
            if not tmp.exists() or tmp.stat().st_size == 0: raise RuntimeError('Downloaded root filesystem is empty')
            tmp.replace(path)
        finally: tmp.unlink(missing_ok=True)

    @staticmethod
    def _extract(archive, destination, compression):
        if not hasattr(tarfile, 'data_filter'):
            raise RuntimeError('Python 3.11.4+ is required for safe root filesystem extraction')
        destination = Path(destination).resolve()
        def safe_filter(member, extraction_path):
            name = member.name
            if name.startswith('/'):
                raise tarfile.FilterError(f'Unsafe absolute archive path: {name}')
            normalized = posixpath.normpath(name)
            if normalized == '..' or normalized.startswith('../'):
                raise tarfile.FilterError(f'Path traversal in archive: {name}')
            if member.isdev() or member.isfifo(): return None
            member = copy.copy(member)
            if member.issym() and member.linkname.startswith('/'):
                member.linkname = posixpath.relpath(member.linkname.lstrip('/'), posixpath.dirname(member.name) or '.')
            if member.islnk() and member.linkname.startswith('/'):
                member.linkname = member.linkname.lstrip('/')
            return tarfile.data_filter(member, str(destination))
        mode = 'r:xz' if compression == 'xz' else 'r:gz'
        with tarfile.open(archive, mode) as tf: tf.extractall(path=destination, filter=safe_filter)

    @classmethod
    def _root(cls, name):
        root = VPS_DIR / cls._valid_name(name)
        if not root.is_dir(): raise RuntimeError(f'PRoot VPS filesystem not found: {name}')
        return root

    @classmethod
    def _base_args(cls, name):
        binary = cls._ensure_proot(); root = cls._root(name)
        resolv = root / 'etc/resolv.conf'; resolv.parent.mkdir(parents=True, exist_ok=True)
        if resolv.is_symlink(): resolv.unlink()
        resolv.write_text(DEFAULT_RESOLV, encoding='utf-8')
        args = [binary, '-0', '-r', str(root)]
        for host_path in ('/dev','/proc','/sys'):
            if Path(host_path).exists(): args += ['-b', host_path]
        args += ['-b', f'{resolv}:/etc/resolv.conf', '-w', '/root']
        return args

    @classmethod
    def create(cls, name, image='ubuntu:22.04', ram_mb=None, cpu=None, disk_gb=None):
        name = cls._valid_name(name); cls._ensure_proot()
        if name in cls.list_vps(): raise RuntimeError(f'PRoot VPS {name} already exists')
        key = image.strip().lower()
        if key not in OS_IMAGES:
            # Accept the OS labels saved by the existing panel.
            aliases = {'ubuntu 24.04':'ubuntu:24.04','ubuntu 22.04':'ubuntu:22.04','debian 12':'images:debian/12','debian 13':'images:debian/13','alpine':'alpine:latest'}
            key = aliases.get(key, key)
        if key not in OS_IMAGES: raise ValueError(f'Unsupported PRoot image: {image}')
        os_key, url, compression = OS_IMAGES[key]
        dest = VPS_DIR / name; archive = DOWNLOAD_DIR / f'{name}.rootfs.tar' 
        dest.mkdir(parents=True, exist_ok=False)
        try:
            cls._download(url, archive); cls._extract(archive, dest, compression)
            for d in ('root','tmp','dev','proc','sys','run','etc'): (dest/d).mkdir(parents=True, exist_ok=True)
            (dest/'tmp').chmod(0o1777)
            (dest/'etc/resolv.conf').write_text(DEFAULT_RESOLV, encoding='utf-8')
            metadata = {'name':name,'os':os_key,'ram_mb':int(ram_mb or 0),'cpu':float(cpu or 0),'disk_gb':int(disk_gb or 0),'created':time.strftime('%Y-%m-%d %H:%M:%S'),'state':'stopped','limitations':'PRoot does not enforce CPU, RAM, disk quotas, or network isolation.'}
            (dest/'.nrb-proot.json').write_text(json.dumps(metadata,indent=2),encoding='utf-8')
            return metadata
        except Exception:
            shutil.rmtree(dest, ignore_errors=True); raise
        finally: archive.unlink(missing_ok=True)

    @classmethod
    def _pidfile(cls, name): return VPS_DIR / f'.{cls._valid_name(name)}.pid'

    @classmethod
    def _running(cls, name):
        p=cls._pidfile(name)
        if not p.exists(): return False
        try:
            pid=int(p.read_text().strip()); os.kill(pid,0); return True
        except Exception: p.unlink(missing_ok=True); return False

    @classmethod
    def _stop(cls, name):
        p=cls._pidfile(name)
        if p.exists():
            try:
                pid=int(p.read_text().strip()); os.killpg(pid, signal.SIGTERM)
                for _ in range(30):
                    try: os.kill(pid,0); time.sleep(.1)
                    except ProcessLookupError: break
                else: os.killpg(pid, signal.SIGKILL)
            except Exception: pass
            p.unlink(missing_ok=True)
        return True

    @classmethod
    def _exec(cls, name, payload, timeout=120):
        args=cls._base_args(name); root=cls._root(name)
        shell='/bin/bash' if (root/'bin/bash').exists() else '/bin/sh'
        env={**os.environ,'HOME':'/root','USER':'root','LOGNAME':'root','SHELL':shell,'TERM':'xterm-256color','PROOT_NO_SECCOMP':'1'}
        p=subprocess.run(args+[shell,'-lc',payload],capture_output=True,text=True,timeout=timeout,env=env)
        output=(p.stdout or '') + (p.stderr or '')
        if p.returncode: raise RuntimeError(output.strip()[-4000:] or f'Guest command failed ({p.returncode})')
        return output.strip() or True

    @classmethod
    def _port_proxy(cls, name, command, remove=False):
        m=re.search(r'(tcp|udp)_proxy_(\d+)',command)
        target=re.search(r'connect=(?:tcp|udp):127\.0\.0\.1:(\d+)',command)
        if not m: return True
        proto,host=m.group(1),int(m.group(2)); pidfile=Path('/tmp')/f'nrb-proot-{name}-{proto}-{host}.pid'
        if remove:
            try: os.kill(int(pidfile.read_text()),signal.SIGTERM)
            except Exception: pass
            pidfile.unlink(missing_ok=True); return True
        if not target: return True
        if not shutil.which('socat'): raise RuntimeError('socat is required for host port forwarding')
        sock=socket.socket();
        try: sock.bind(('0.0.0.0',host))
        finally: sock.close()
        proc=subprocess.Popen(['socat',f'{proto.upper()}-LISTEN:{host},reuseaddr,fork',f'{proto.upper()}:127.0.0.1:{int(target.group(1))}'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
        pidfile.write_text(str(proc.pid)); return True

    @classmethod
    def _run_sync(cls, name, command, timeout=120):
        c=command.strip()
        if c.startswith('init '):
            parts=shlex.split(c); image=parts[1] if len(parts)>1 else 'ubuntu:22.04'; vname=parts[2] if len(parts)>2 else name
            ram=cpu=disk=None; i=3
            while i<len(parts):
                if parts[i] in ('-m','--memory') and i+1<len(parts):
                    raw=parts[i+1].lower(); val=re.sub(r'[^0-9.]','',raw); ram=int(float(val)*(1024 if raw.endswith(('gb','g')) else 1)); i+=2
                elif parts[i] in ('-c','--cpus') and i+1<len(parts): cpu=float(parts[i+1]); i+=2
                elif parts[i] in ('-d','--disk') and i+1<len(parts): disk=int(float(re.sub(r'[^0-9.]','',parts[i+1]))); i+=2
                else: i+=1
            return str(cls.create(vname,image,ram,cpu,disk))
        if c.startswith('start '):
            if cls._running(name): return True
            args=cls._base_args(name); root=cls._root(name); shell='/bin/bash' if (root/'bin/bash').exists() else '/bin/sh'
            env={**os.environ,'HOME':'/root','USER':'root','LOGNAME':'root','SHELL':shell,'PROOT_NO_SECCOMP':'1'}
            proc=subprocess.Popen(args+[shell,'-lc','while :; do sleep 3600; done'],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env,start_new_session=True)
            cls._pidfile(name).write_text(str(proc.pid)); return True
        if c.startswith('stop ') or c.startswith('delete '):
            cls._stop(name)
            if c.startswith('delete '):
                shutil.rmtree(cls._root(name),ignore_errors=True); return True
            return True
        if c.startswith('restart '): cls._stop(name); return cls._run_sync(name,'start '+name,timeout)
        if c.startswith('freeze ') or c.startswith('unfreeze '): raise RuntimeError('Pause/resume is not supported by this PRoot runtime.')
        if c.startswith('info '):
            root=cls._root(name); meta={}
            try: meta=json.loads((root/'.nrb-proot.json').read_text())
            except Exception: pass
            return f"Status: {'Running' if cls._running(name) else 'Stopped'}\nRuntime: PRoot\nOS: {meta.get('os','Unknown')}\nPrivate IP: Not available (shared host network)"
        if c.startswith('exec '):
            rest=c[5:]
            if ' -- ' in rest: _,payload=rest.split(' -- ',1); payload=payload.lstrip()
            else:
                parts=shlex.split(rest); payload=' '.join(parts[1:])
            if len(payload)>=2 and payload[0] in ('\"',"'") and payload[-1]==payload[0]:
                try:
                    decoded=shlex.split(payload)
                    if len(decoded)==1: payload=decoded[0]
                except ValueError: pass
            return cls._exec(name,payload,timeout)
        if c.startswith('config set '):
            # These are recorded by the panel only; PRoot has no hard quota enforcement.
            return 'PRoot note: resource settings are metadata only; no hard limits are enforced.'
        if c.startswith('config device add '): return cls._port_proxy(name,c,False)
        if c.startswith('config device remove '): return cls._port_proxy(name,c,True)
        if c.startswith('config '): return True
        return cls._exec(name,c,timeout)

    @classmethod
    async def run(cls,name,command,timeout=120): return await asyncio.to_thread(cls._run_sync,name,command,timeout)
    @classmethod
    async def update(cls,name,privileged=False,ram_mb=None,cpu=None): return True
    @classmethod
    def translate_command(cls,name,command): return command
    @classmethod
    def list_vps(cls):
        VPS_DIR.mkdir(parents=True,exist_ok=True)
        return sorted(p.name for p in VPS_DIR.iterdir() if p.is_dir() and not p.name.startswith('.'))
    @classmethod
    def exists(cls,name): return (VPS_DIR/cls._valid_name(name)).is_dir()
    @classmethod
    def status(cls,name): return 'running' if cls._running(name) else 'stopped'


class LocalSFTP:
    """Small SFTP-compatible adapter for the panel file manager, rooted in one VPS tree."""
    def __init__(self, name):
        self.root = ProotRuntime._root(name).resolve()

    def _path(self, guest_path):
        raw = str(guest_path or '/')
        if '\x00' in raw: raise ValueError('Invalid path')
        target = (self.root / raw.lstrip('/')).resolve()
        try: target.relative_to(self.root)
        except ValueError: raise PermissionError('Path escapes this VPS filesystem')
        return target

    def listdir_attr(self, guest_path):
        import stat as statmod
        from types import SimpleNamespace
        folder = self._path(guest_path)
        items=[]
        for item in folder.iterdir():
            st=item.lstat()
            items.append(SimpleNamespace(filename=item.name, st_mode=st.st_mode, st_size=st.st_size,
                                         st_mtime=st.st_mtime, st_uid=st.st_uid, st_gid=st.st_gid))
        return items

    def put(self, local_path, guest_path):
        import shutil as _shutil
        dest=self._path(guest_path); dest.parent.mkdir(parents=True,exist_ok=True); _shutil.copy2(local_path,dest)

    def get(self, guest_path, local_path):
        import shutil as _shutil
        src=self._path(guest_path)
        if not src.is_file(): raise FileNotFoundError(str(guest_path))
        _shutil.copy2(src,local_path)

    def remove(self, guest_path): self._path(guest_path).unlink()
    def rmdir(self, guest_path): self._path(guest_path).rmdir()
    def rename(self, old_path, new_path): self._path(old_path).rename(self._path(new_path))
    def mkdir(self, guest_path): self._path(guest_path).mkdir(parents=False,exist_ok=False)
    def close(self): return None

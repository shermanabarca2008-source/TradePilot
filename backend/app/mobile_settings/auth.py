"""Token de desarrollo local de 256 bits, separado de credenciales del bróker."""
from pathlib import Path
import hmac
import os
import re
import secrets
import stat
import tempfile
from .store import SettingsError,need

TOKEN_PATH=Path(__file__).resolve().parents[2]/'data'/'mobile_control_token.key'
TOKEN_RE=re.compile(r'[0-9a-f]{64}\Z')

class TokenFile:
    def __init__(self,path=None):
        self.path=Path(TOKEN_PATH if path is None else path)

    def read(self):
        try:
            fd=os.open(self.path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,'rb') as file:
                st=os.fstat(file.fileno())
                need(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid()
                     and stat.S_IMODE(st.st_mode)==0o600,'control_token_permissions_invalid',503)
                raw=file.read(66)
            text=raw.decode('ascii')
            token=text.removesuffix('\n')
            need(TOKEN_RE.fullmatch(token) is not None,'control_token_invalid',503)
            return token
        except SettingsError:
            raise
        except (OSError,ValueError,UnicodeError):
            raise SettingsError('control_token_unavailable',503) from None

    def create(self,rotate=False):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        if not rotate:
            try:
                fd=os.open(self.path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            except FileExistsError:
                return self.read()
            with os.fdopen(fd,'w',encoding='ascii') as file:
                file.write(secrets.token_hex(32)+'\n')
                file.flush()
                os.fsync(file.fileno())
        else:
            # No sustituir enlaces ni token con permisos inesperados.
            self.read()
            fd,name=tempfile.mkstemp(prefix='.control-token-',suffix='.key',dir=self.path.parent)
            try:
                with os.fdopen(fd,'w',encoding='ascii') as file:
                    file.write(secrets.token_hex(32)+'\n')
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(name,self.path)
            finally:
                if os.path.exists(name):
                    os.unlink(name)
        return self.read()

    def authorize(self,header):
        match=re.fullmatch(r'Bearer ([0-9a-f]{64})',header or '')
        if match is None:
            raise SettingsError('control_auth_required',401)
        expected=self.read()
        if not hmac.compare_digest(expected,match.group(1)):
            raise SettingsError('control_auth_required',401)

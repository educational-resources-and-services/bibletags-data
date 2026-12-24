"""Package and test an isolated copy. No cloud access or handler invocations."""
import hashlib
from pathlib import Path
import os
import subprocess
import tempfile
import zipfile

root = Path('candidate')
root.mkdir()
archive = root / 'bibletags.zip'
files = [Path(p) for p in ('app.js', 'crons.js', 'package.json', 'package-lock.json')]
for directory in ('src', 'crons', 'node_modules'):
    for p in Path(directory).rglob('*'):
        if '.bin' in p.parts or p.parts[:2] in [('src','scripts'), ('src','data')]:
            continue
        if p.is_dir() and not p.is_symlink(): continue
        if p.is_symlink() or p.name in ('.env', '.npmrc', 'credentials') or p.suffix in ('.key','.p12','.sql'):
            raise ValueError(f'Inspect {p}')
        if p.is_file():
            files.append(p)
with zipfile.ZipFile(archive, 'w') as z:
    z.writestr(zipfile.ZipInfo('release-format.json'), b'{"format":1,"target":"bibletags-staging-api"}\n')
    for p in sorted(files):
        entry = zipfile.ZipInfo(p.as_posix())
        entry.external_attr = 0o100644 << 16
        z.writestr(entry, p.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
with tempfile.TemporaryDirectory() as tmp, zipfile.ZipFile(archive) as z:
    size = sum(f.file_size for f in z.infolist())
    if size >= 250 * 1024 * 1024:
        raise ValueError('Exceeds Lambda size limit')
    z.extractall(tmp)
    subprocess.run(['node', '-e', r"""
const assert = require('node:assert/strict')
for(const name of ['app','crons']) assert.equal(typeof require('./'+name).handler,'function')
const {schema} = require('./src/schema')
assert.deepEqual(require('graphql').validateSchema(schema), [])
for(const name of ['verse','chapter','tagSets','definition']) assert.ok(schema.getQueryType().getFields()[name])
assert.equal(process.env.RDS_DATABASE, 'BibleTags')
assert.match(process.env.RDS_HOST, /^group-staging\./)
assert.equal(process.env.AWS_DOWNLOADS_BUCKET, 'none')
"""], check=True, cwd=tmp, env=dict(PATH=os.environ['PATH'],STAGE='staging',AWS_EC2_METADATA_DISABLED='true'))
digest = hashlib.sha256(archive.read_bytes()).hexdigest()
(root / 'SHA256SUMS').write_text(digest + '  bibletags.zip\n')
print('Verified both imports, staging settings and schema.', size, 'unpacked bytes.', digest)

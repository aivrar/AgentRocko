"""Prepare optional Whisper packs from OpenAI's pinned release manifest.

Only metadata and the license are read. Every checkpoint is hash-verified by
AR's normal managed-content transaction when installed; no inference claim.
"""
from __future__ import annotations
import ast
import copy
import hashlib
import json
from pathlib import Path
import sys
import urllib.request
import uuid

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'src'))
from agent_rocko.asr_choices import WHISPER_CHOICES
REF='31243bad24cc746f07d4c8bfdd2d974872cb1803'

def get(url, *, head=False):
    with urllib.request.urlopen(urllib.request.Request(url,method='HEAD' if head else 'GET',
               headers={'User-Agent':'AgentRocko-content-metadata'}),timeout=30) as response:
        return dict(response.headers) if head else response.read()

def dump(path,value):
    path=ROOT/path
    ending=b'\r\n' if path.exists() and b'\r\n' in path.read_bytes() else b'\n'
    data=(json.dumps(value,ensure_ascii=False,indent=2)+'\n').encode().replace(b'\n',ending)
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest(),len(data)

def main():
    source=get(f'https://raw.githubusercontent.com/openai/whisper/{REF}/whisper/__init__.py')
    tree=ast.parse(source)
    models=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign)
                and any(isinstance(t,ast.Name) and t.id=='_MODELS' for t in n.targets))
    base=json.loads((ROOT/'config/product/component-packs/tts.whisper.json').read_bytes())
    catalog_path=Path('config/product/optional-components.json')
    catalog=json.loads((ROOT/catalog_path).read_bytes())
    template=next(row for row in catalog['components'] if row['id']=='tts.whisper')
    for size,profile in WHISPER_CHOICES.items():
        if size=='base': continue
        component=profile['component_id']
        url=models[size]
        digest=url.split('/')[-2]
        assert len(digest)==64 and profile['checkpoint']==url.split('/')[-1]
        headers={key.casefold():value for key,value in get(url,head=True).items()}
        length=int(headers['content-length'])
        assert 50*1024**2 < length < 4*1024**3
        version='20250625+'+size
        asset=f'config/product/component-pack-assets/{component}.cdx.json'
        sbom={'bomFormat':'CycloneDX','specVersion':'1.6',
              'serialNumber':'urn:uuid:'+str(uuid.uuid5(uuid.NAMESPACE_URL,component+'@'+REF)),
              'version':1,'metadata':{'component':{'type':'machine-learning-model',
                 'bom-ref':component+'@'+version,'name':'OpenAI Whisper '+size,'version':version,
                 'publisher':'OpenAI','licenses':[{'license':{'id':'MIT'}}],
                 'hashes':[{'alg':'SHA-256','content':digest}],
                 'externalReferences':[{'type':'distribution','url':url},
                                       {'type':'vcs','url':'https://github.com/openai/whisper/tree/'+REF}]}},
              'components':[]}
        sbom_digest,sbom_bytes=dump(Path(asset),sbom)
        evidence={'schema_version':1,'component_id':component,'scope':'exact_pinned_content_only',
                  'source_release':REF,'source_manifest_sha256':hashlib.sha256(source).hexdigest(),
                  'source_uri':url,'checkpoint_sha256':digest,'checkpoint_bytes':length,
                  'limits':['Published digest and HTTP length only; no weights downloaded or inference claimed.',
                            'Managed acquisition must verify the complete downloaded checkpoint.']}
        evidence_digest,_=dump(Path(f'docs/qualification/2026-10-26-{component}-content.json'),evidence)
        pack=copy.deepcopy(base)
        pack.update(entry_id=component,version=version,ref=REF,qualification_evidence_sha256=evidence_digest)
        next(row for row in pack['files'] if row['role']=='model').update(
            relative_path='whisper/'+profile['checkpoint'],sha256=digest,size_bytes=length,source_uri=url)
        next(row for row in pack['files'] if row['role']=='sbom').update(
            sha256=sbom_digest,size_bytes=sbom_bytes,source_uri='ar-bundled://product/'+asset)
        pack['sbom']['sha256']=sbom_digest
        pack_path=f'config/product/component-packs/{component}.json'
        dump(Path(pack_path),pack)
        row=next((item for item in catalog['components'] if item['id']==component),None)
        if row is None:
            row=copy.deepcopy(template)
            catalog['components'].append(row)
        row.update(id=component,display_name='Whisper '+size+' transcription',
                   description=profile['note']+'. Optional exact checkpoint for the shared recognizer worker.',
                   capabilities=['speech.transcription.whisper.'+size],depends_on=['tts.whisper'])
        row['target'].update(version=version,ref=REF,source=pack_path,qualification_status='pending_ar_qualification')
        row['estimate']['download_bytes']=sum(item['size_bytes'] for item in pack['files'])
        print(json.dumps({'component':component,'bytes':length,'sha256':digest}),flush=True)
    dump(catalog_path,catalog)

if __name__=='__main__': main()

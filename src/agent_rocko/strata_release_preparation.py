"""Exact publisher component selection for the existing Strata runtime adapter.

The desktop release, engine and Python control package have separate versions.
Only one unambiguous Linux CUDA engine/control pair from an exact release is used.
The desktop app, installer scripts and model acquisition are never invoked.
"""
from pathlib import Path, PurePosixPath
import hashlib
import json
import re
import tarfile
import time
from urllib.parse import quote, unquote
import urllib.request

from .bounded_json import loads_bounded_json
from .native_cli_updates import BoundedNativeCliUpdateFetcher
from .upstream_component_releases import validate_resolved_release

RECIPE = 'strata-release-components'
_VERSION = r'[0-9]+(?:\.[0-9]+){2,3}'
_TAG_REF = r'[A-Za-z0-9][A-Za-z0-9._+-]{0,127}'
_ENGINE_NAME = r'strata-engine-(' + _VERSION + r')-linux-x86_64-cuda-cuda13\.tar\.gz'
_Q4_LITE_NAME = r'strata-q4-lite-(' + _VERSION + r')-linux-x86_64-cuda-cuda13\.tar\.gz'
_ANY_ENGINE_NAME = r'strata-(?:engine|q4-lite)-(' + _VERSION + r')-linux-x86_64-cuda-cuda13\.tar\.gz'
_CONTROL_NAME = r'strata-control-(' + _VERSION + r')-linux-x86_64\.tar\.gz'
_ASSET_FIELDS = {'url', 'bytes', 'sha256', 'release_ref', 'release_prerelease'}
_REVIEW_FIELDS = {'schema_version', 'release', 'architecture', 'recipe', 'cuda', 'asset', 'control_asset', 'adapter_sha256',
    'component_version', 'python_family', 'download_bytes_upper_bound', 'expanded_bytes_upper_bound',
    'may_compile', 'working_runtime_unchanged_during_preparation'}


def validate_component_review(value):
    native = value.get('native_build') if isinstance(value, dict) else None
    fields = set(value) - {'native_build'} if isinstance(value, dict) else set()
    if (not isinstance(value, dict) or fields not in (_REVIEW_FIELDS, _REVIEW_FIELDS | {'control_version'}) or type(value['schema_version']) is not int or value['schema_version'] != 1
            or value['recipe'] != RECIPE or value['architecture'] != 'x86_64' or value['cuda'] is not True
            or value['python_family'] != '3.12' or value['may_compile'] is not (native is not None)
            or value['working_runtime_unchanged_during_preparation'] is not True
            or not isinstance(value['component_version'], str)
            or re.fullmatch(_VERSION, value['component_version']) is None
            or not isinstance(value.get('control_version', value['component_version']), str)
            or re.fullmatch(_VERSION, value.get('control_version', value['component_version'])) is None
            or not isinstance(value['adapter_sha256'],str) or re.fullmatch('[0-9a-f]{64}',value['adapter_sha256']) is None):
        raise ValueError('Strata component preparation differs from its known Linux recipe')
    source = validate_resolved_release(value['release'])
    if source['component_id'] != 'inference.strata' or source['channel'] not in {'stable', 'explicit'}:
        raise ValueError('Current Strata requires an exact published component release')
    expected_names = {
        'asset': (
            f"strata-engine-{value['component_version']}-linux-x86_64-cuda-cuda13.tar.gz",
            f"strata-q4-lite-{value['component_version']}-linux-x86_64-cuda-cuda13.tar.gz",
        ),
        'control_asset': (
            f"strata-control-{value.get('control_version', value['component_version'])}-linux-x86_64.tar.gz",
        ),
    }
    for field, names in expected_names.items():
        asset = value[field]
        if (not isinstance(asset, dict) or set(asset) != _ASSET_FIELDS
                or not isinstance(asset['release_ref'], str)
                or re.fullmatch(_TAG_REF, asset['release_ref']) is None
                or asset['url'] not in {
                    'https://github.com/Niko1221/Strata/releases/download/' + quote(asset['release_ref'], safe='') + '/' + name
                    for name in names
                }
                or type(asset['release_prerelease']) is not bool
                or (source['channel'] == 'stable' and asset['release_prerelease'])
                or type(asset['bytes']) is not int or not 1 <= asset['bytes'] <= (2 * 1024**3 if field == 'asset' else 256 * 1024**2)
                or not isinstance(asset['sha256'], str) or re.fullmatch(r'[0-9a-f]{64}', asset['sha256']) is None):
            raise ValueError('Strata component asset differs from its exact reviewed publisher input')
    if (value['asset']['release_ref'] == value['control_asset']['release_ref']
            and value['asset']['release_prerelease'] != value['control_asset']['release_prerelease']):
        raise ValueError('Strata component release flags differ')
    if 'native_build' in value:
        from .strata_native_preparation import ENGINE_SHA256, validate
        if native is None or value['asset']['sha256'] != ENGINE_SHA256:
            raise ValueError('Strata patched native build requires its exact publisher engine')
        validate(native)
    if (type(value['download_bytes_upper_bound']) is not int
            or value['download_bytes_upper_bound'] != sum(value[field]['bytes'] for field in expected_names) + (640 if native else 128) * 1024**2
            or value['expanded_bytes_upper_bound'] != (12 if native else 8) * 1024**3):
        raise ValueError('Strata component preparation bounds differ')
    return value


def _read_strata_feed(url):
    """Read the official Strata release's bounded strata-feed.json asset."""
    from .native_artifact_acquisition import _BoundedHttpsRedirectHandler
    from .native_release_preparation import _HOSTS
    if not isinstance(url, str) or not url.startswith('https://github.com/Niko1221/Strata/releases/download/'):
        raise ValueError('Strata release feed left its official GitHub release host')
    opener = urllib.request.build_opener(_BoundedHttpsRedirectHandler(_HOSTS))
    request = urllib.request.Request(
        url,
        headers={'User-Agent': 'Agent-Rocko-optional-release/1', 'Accept': 'application/json', 'Accept-Encoding': 'identity'},
    )
    with opener.open(request, timeout=5) as response:
        if response.status != 200:
            raise ValueError('Strata release feed did not return HTTP 200')
        raw_length = response.headers.get('Content-Length')
        if raw_length is not None and int(raw_length) > 1024**2:
            raise ValueError('Strata release feed exceeds its size bound')
        return response.read(1024**2 + 1)


def _fetch_release_metadata(fetcher, tag_ref, *, require_stable):
    metadata = loads_bounded_json(fetcher.fetch(
        'https://api.github.com/repos/Niko1221/Strata/releases/tags/' + quote(tag_ref, safe=''),
        accept='application/json', timeout_seconds=3), max_bytes=1024**2)
    if (not isinstance(metadata, dict) or metadata.get('tag_name') != tag_ref
            or metadata.get('draft') is not False or type(metadata.get('prerelease')) is not bool
            or not isinstance(metadata.get('assets'), list) or len(metadata['assets']) > 128
            or (require_stable and metadata['prerelease'])):
        raise ValueError('Strata did not publish a matching exact component release')
    assets = {}
    for row in metadata['assets']:
        if not isinstance(row, dict) or not isinstance(row.get('name'), str):
            raise ValueError('Strata publisher returned invalid component assets')
        if row['name'] in assets:
            raise ValueError('Strata publisher repeated a component asset')
        assets[row['name']] = row
    return metadata, assets


def _parse_feed_package_url(raw_url, *, default_tag, name_pattern):
    if not isinstance(raw_url, str) or not raw_url:
        raise ValueError('Strata release feed contains an invalid package URL')
    if '/' not in raw_url and '\\' not in raw_url:
        tag, name = default_tag, raw_url
    else:
        match = re.fullmatch(
            r'https://github\.com/Niko1221/Strata/releases/download/([^/?#\\]+)/([^/?#\\]+)',
            raw_url,
        )
        if match is None:
            raise ValueError('Strata release feed package left its official GitHub release host')
        tag = unquote(match[1])
        if re.fullmatch(_TAG_REF, tag) is None or match[1] != quote(tag, safe=''):
            raise ValueError('Strata release feed package has an invalid release tag')
        name = match[2]
    name_match = re.fullmatch(name_pattern, name)
    if name_match is None:
        raise ValueError('Strata release feed package does not match the expected Linux component archive')
    return tag, name, name_match[1]


def _select_feed_components(source, metadata, assets, *, fetcher, feed_reader):
    feed_row = assets['strata-feed.json']
    expected_feed_url = (
        'https://github.com/Niko1221/Strata/releases/download/'
        + quote(source['upstream_ref'], safe='')
        + '/strata-feed.json'
    )
    feed_size = feed_row.get('size')
    feed_digest = feed_row.get('digest')
    if (feed_row.get('browser_download_url') != expected_feed_url
            or type(feed_size) is not int or not 1 <= feed_size <= 1024**2
            or not isinstance(feed_digest, str)
            or re.fullmatch(r'sha256:[0-9a-f]{64}', feed_digest) is None):
        raise ValueError('Strata release feed lacks exact bounded metadata')
    raw_feed = (feed_reader or _read_strata_feed)(expected_feed_url)
    if (not isinstance(raw_feed, bytes) or len(raw_feed) != feed_size
            or hashlib.sha256(raw_feed).hexdigest() != feed_digest[7:]):
        raise ValueError('Strata release feed failed its exact size or digest check')
    feed = loads_bounded_json(raw_feed, max_bytes=1024**2)
    if (not isinstance(feed, dict) or type(feed.get('schema_version')) is not int
            or feed['schema_version'] != 1):
        raise ValueError('Strata release feed schema is unsupported')
    control_section = feed.get('control')
    engine_section = feed.get('engine')
    if (not isinstance(control_section, dict) or not isinstance(control_section.get('packages'), list)
            or len(control_section['packages']) > 128
            or not isinstance(engine_section, dict) or not isinstance(engine_section.get('packages'), list)
            or len(engine_section['packages']) > 128):
        raise ValueError('Strata release feed is missing valid control or engine package listings')
    control_rows = [
        pkg for pkg in control_section['packages']
        if isinstance(pkg, dict) and pkg.get('platform') == 'linux-x86_64'
    ]
    if len(control_rows) != 1:
        raise ValueError('Strata release feed needs one unambiguous Linux x86_64 control package')
    control_pkg = control_rows[0]
    control_tag, control_name, control_version = _parse_feed_package_url(
        control_pkg.get('url'), default_tag=source['upstream_ref'], name_pattern=_CONTROL_NAME)
    if 'version' in control_section and control_section['version'] != control_version:
        raise ValueError('Strata release feed control version differs from its package archive')
    if 'version' in control_pkg and control_pkg['version'] != control_version:
        raise ValueError('Strata release feed control package version differs from its archive')
    # Prefer the q4_lite shape engine when published in strata-feed.json because
    # its archive ships BOTH the standard `strata` binary AND `strata-q4-lite`
    # (for Qwen4-35B-A3B) + `strata-vision` + CUDA 13 libraries in one bundle.
    shape_section = feed.get('shape_engines')
    q4_lite_rows = []
    if isinstance(shape_section, dict) and isinstance(shape_section.get('packages'), list) and len(shape_section['packages']) <= 256:
        for pkg in shape_section['packages']:
            if (not isinstance(pkg, dict) or pkg.get('platform') != 'linux-x86_64'
                    or pkg.get('backend') != 'cuda' or pkg.get('shape') != 'q4_lite'):
                continue
            raw_url = pkg.get('url')
            tail = raw_url.rsplit('/', 1)[-1] if isinstance(raw_url, str) else ''
            if pkg.get('variant') == 'cuda13' or re.fullmatch(_Q4_LITE_NAME, tail) is not None:
                q4_lite_rows.append(pkg)
    if len(q4_lite_rows) > 1:
        matched_control = [pkg for pkg in q4_lite_rows if pkg.get('version') == control_version]
        if len(matched_control) == 1:
            q4_lite_rows = matched_control
        else:
            def _ver_key(ver):
                return tuple(int(part) for part in ver.split('.'))
            ctrl_key = _ver_key(control_version)
            compatible = [
                pkg for pkg in q4_lite_rows
                if isinstance(pkg.get('version'), str)
                and re.fullmatch(_VERSION, pkg['version']) is not None
                and (
                    pkg.get('min_runtime') is None
                    or (
                        isinstance(pkg.get('min_runtime'), str)
                        and re.fullmatch(_VERSION, pkg['min_runtime']) is not None
                        and _ver_key(pkg['min_runtime']) <= ctrl_key
                    )
                )
            ]
            if compatible:
                best_ver = max(_ver_key(pkg['version']) for pkg in compatible)
                best_rows = [pkg for pkg in compatible if _ver_key(pkg['version']) == best_ver]
                if len(best_rows) == 1:
                    q4_lite_rows = best_rows
    if len(q4_lite_rows) == 1:
        engine_pkg = q4_lite_rows[0]
        engine_pattern = _Q4_LITE_NAME
    else:
        engine_rows = []
        for pkg in engine_section['packages']:
            if not isinstance(pkg, dict) or pkg.get('platform') != 'linux-x86_64' or pkg.get('backend') != 'cuda':
                continue
            raw_url = pkg.get('url')
            tail = raw_url.rsplit('/', 1)[-1] if isinstance(raw_url, str) else ''
            if pkg.get('variant') == 'cuda13' or re.fullmatch(_ENGINE_NAME, tail) is not None:
                engine_rows.append(pkg)
        if len(engine_rows) != 1:
            raise ValueError('Strata release feed needs one unambiguous Linux x86_64 CUDA 13 engine package')
        engine_pkg = engine_rows[0]
        engine_pattern = _ENGINE_NAME
    if 'variant' in engine_pkg and engine_pkg['variant'] != 'cuda13':
        raise ValueError('Strata release feed engine package variant is not cuda13')
    engine_tag, engine_name, engine_version = _parse_feed_package_url(
        engine_pkg.get('url'), default_tag=source['upstream_ref'], name_pattern=engine_pattern)
    if engine_pkg.get('version') != engine_version:
        raise ValueError('Strata release feed engine version differs from its package archive')
    releases = {source['upstream_ref']: (metadata, assets)}

    def resolve_feed_asset(tag, name, pkg):
        feed_sha256 = pkg.get('sha256')
        if not isinstance(feed_sha256, str) or re.fullmatch(r'[0-9a-f]{64}', feed_sha256) is None:
            raise ValueError('Strata release feed package lacks a valid SHA-256')
        if tag not in releases:
            releases[tag] = _fetch_release_metadata(fetcher, tag, require_stable=source['channel'] == 'stable')
        tag_metadata, tag_assets = releases[tag]
        row = tag_assets.get(name)
        if row is None:
            raise ValueError('Strata release feed package was not published in its exact GitHub release')
        expected_url = 'https://github.com/Niko1221/Strata/releases/download/' + quote(tag, safe='') + '/' + name
        size = row.get('size')
        if (row.get('browser_download_url') != expected_url or type(size) is not int or size < 1
                or row.get('digest') != 'sha256:' + feed_sha256):
            raise ValueError('Strata release feed package differs from its exact GitHub release asset')
        if 'size' in pkg and (type(pkg['size']) is not int or pkg['size'] != size):
            raise ValueError('Strata release feed package size differs from its GitHub release asset')
        return {'url': expected_url, 'bytes': size, 'sha256': feed_sha256,
            'release_ref': tag, 'release_prerelease': tag_metadata['prerelease']}

    engine = resolve_feed_asset(engine_tag, engine_name, engine_pkg)
    control = resolve_feed_asset(control_tag, control_name, control_pkg)
    return engine_version, control_version, engine, control


def component_review(release, *, architecture, fetcher=None, feed_reader=None):
    source = validate_resolved_release(release)
    if architecture != 'x86_64' or source['component_id'] != 'inference.strata' or source['channel'] not in {'stable', 'explicit'}:
        raise ValueError('Strata current components require a published Linux x86_64 release')
    active_fetcher = fetcher or BoundedNativeCliUpdateFetcher()
    metadata, assets = _fetch_release_metadata(
        active_fetcher, source['upstream_ref'], require_stable=source['channel'] == 'stable')
    engines, q4_lites, controls = [], [], []
    for name in assets:
        match = re.fullmatch(_ENGINE_NAME, name)
        if match is not None:
            engines.append((match[1], name))
        match = re.fullmatch(_Q4_LITE_NAME, name)
        if match is not None:
            q4_lites.append((match[1], name))
        match = re.fullmatch(_CONTROL_NAME, name)
        if match is not None:
            controls.append((match[1], name))
    selected_engines = q4_lites if len(q4_lites) == 1 and len(engines) <= 1 else engines
    if len(selected_engines) == 1 and len(controls) == 1:
        version, engine_name = selected_engines[0]
        control_version, control_name = controls[0]
        def asset(name):
            row = assets[name]
            digest = row.get('digest')
            if not isinstance(digest, str) or not digest.startswith('sha256:'):
                raise ValueError('Strata component has no publisher SHA-256')
            return {'url': row.get('browser_download_url'), 'bytes': row.get('size'), 'sha256': digest[7:],
                'release_ref': source['upstream_ref'], 'release_prerelease': metadata['prerelease']}
        engine, control = asset(engine_name), asset(control_name)
    elif 'strata-feed.json' in assets:
        version, control_version, engine, control = _select_feed_components(
            source, metadata, assets, fetcher=active_fetcher, feed_reader=feed_reader)
    else:
        raise ValueError('Strata needs one unambiguous headless CUDA engine/control pair from the exact release; no desktop installer was substituted')
    value = {'schema_version': 1, 'release': source, 'architecture': architecture,
        'recipe': RECIPE, 'cuda': True, 'asset': engine, 'control_asset': control, 'component_version': version,
        'control_version': control_version,
        'python_family': '3.12', 'download_bytes_upper_bound': engine['bytes'] + control['bytes'] + 128 * 1024**2,
        'expanded_bytes_upper_bound': 8 * 1024**3, 'may_compile': False,
        'working_runtime_unchanged_during_preparation': True,
        'adapter_sha256':hashlib.sha256(Path(__file__).with_name('strata_runtime_support.py').read_bytes()).hexdigest()}
    from .strata_native_preparation import ENGINE_SHA256, descriptor, detected_architectures
    if engine['sha256'] == ENGINE_SHA256:
        value.update(native_build=descriptor(detected_architectures()), may_compile=True,
            download_bytes_upper_bound=engine['bytes']+control['bytes']+640*1024**2,
            expanded_bytes_upper_bound=12*1024**3)
    return validate_component_review(value)


def component_inputs(review, directory, *, downloader, cancelled, deadline, progress,
                     runner=None, request_factory=None, cancellation=None, max_build_jobs=1):
    """Normalize publisher components into the existing isolated Python layout.

    The interpreter keeps its standard library and notices. Vendor site-packages
    are omitted; the normal exact wheel-only resolver supplies those packages.
    This avoids trusting an ambient/preinstalled package or a dummy installer.
    """
    from .bounded_json import read_bounded_bytes
    from .isolated_python_runtime import extract_owned_archive
    from .native_release_preparation import _check, unpack_release_source, _digest_file
    validate_component_review(review)
    adapter=Path(__file__).with_name('strata_runtime_support.py')
    if hashlib.sha256(adapter.read_bytes()).hexdigest()!=review['adapter_sha256']:
        raise ValueError('The owned Strata adapter changed; review its exact preparation again')
    directory=Path(directory)
    downloads=directory/'component-inputs'
    downloads.mkdir()
    roots={}
    bundle=None
    version=review['component_version']
    for field,name in (('control_asset','control'),('asset','engine')):
        _check(cancelled,deadline)
        asset=review[field]
        archive=downloads/(name+'.tar.gz')
        downloader(asset['url'],archive,maximum_bytes=asset['bytes'],expected_bytes=asset['bytes'],
            expected_sha256=asset['sha256'],deadline=deadline,cancelled=cancelled,progress=progress)
        target=downloads/name
        progress(phase='preparing',message='Checking and arranging the exact Strata '+name+' component')
        extract_owned_archive(archive,target,max_files=40000,max_bytes=2*1024**3)
        roots[name]=target
        if name=='control':
            bundle=json.loads(read_bounded_bytes(target/'BUNDLE.json',max_bytes=1024**2))
            if (bundle.get('schema_version')!=1 or bundle.get('component')!='strata-control' or bundle.get('version')!=review.get('control_version',version)
                    or bundle.get('target')!='linux-x86_64' or bundle.get('acquires_at_runtime') is not False
                    or not isinstance(bundle.get('python'),dict)
                    or re.fullmatch(r'3\.12\.[0-9]{1,2}',str(bundle['python'].get('version'))) is None
                    or not isinstance(bundle.get('installed'),dict) or not 1<=len(bundle['installed'])<=128
                    or any(not isinstance(k,str) or not isinstance(v,str) for k,v in bundle['installed'].items())):
                raise ValueError('Strata control component has an unsupported interpreter or dependency contract')
    control,engine=roots['control'],roots['engine']
    # The publisher's MTP helper uses the gguf-py revision declared in setup.py.
    # Read that declaration as data; never execute the upstream setup program.
    setup=read_bounded_bytes(control/'setup.py',max_bytes=4*1024**2).decode('utf-8')
    pins=re.findall(r'^LLAMA_CPP_COMMIT\s*=\s*["\']([0-9a-f]{40})["\']\s*$',setup,re.MULTILINE)
    if len(pins)!=1:
        raise ValueError('Strata control does not declare one exact gguf-py source revision')
    gguf_url='https://github.com/ggml-org/llama.cpp/archive/'+pins[0]+'.tar.gz'
    gguf_archive=downloads/'gguf-source.tar.gz'
    downloader(gguf_url,gguf_archive,maximum_bytes=64*1024**2,deadline=deadline,cancelled=cancelled,progress=progress)
    gguf_root=downloads/'gguf-source'
    unpack_release_source(gguf_archive,gguf_root,cancelled=cancelled,deadline=deadline)
    if not (gguf_root/'gguf-py/gguf/__init__.py').is_file():
        raise ValueError('The exact Strata gguf-py source is incomplete')
    manifest=json.loads(read_bounded_bytes(engine/'engine-component.json',max_bytes=1024**2))
    variant = manifest.get('variant')
    cuda13_variant = variant == 'cuda13' or (variant is None and '+cuda13' in str(manifest.get('build_id') or ''))
    if (manifest.get('schema_version')!=2 or manifest.get('id') not in {'strata-engine', 'strata-q4-lite'} or manifest.get('version')!=version
            or manifest.get('platform')!='linux-x86_64' or manifest.get('backend')!='cuda'
            or not cuda13_variant or manifest.get('entrypoint')!='strata'
            or not isinstance(manifest.get('files'),list) or not 1<=len(manifest['files'])<=64):
        raise ValueError('Strata engine does not match its reviewed control component')
    declared=set()
    for row in manifest['files']:
        _check(cancelled,deadline)
        name=row.get('path')
        rel_path=PurePosixPath(name) if isinstance(name,str) else None
        valid_member=(isinstance(name,str) and '\\' not in name and not name.startswith('/')
            and rel_path is not None and rel_path.as_posix()==name
            and '..' not in rel_path.parts and '.' not in rel_path.parts
            and (len(rel_path.parts)==1 or (len(rel_path.parts)==2 and rel_path.parts[0]=='licenses')))
        if (not valid_member or name in declared
                or type(row.get('bytes')) is not int or not 1<=row['bytes']<=2*1024**3
                or not isinstance(row.get('sha256'),str) or re.fullmatch('[0-9a-f]{64}',row['sha256']) is None):
            raise ValueError('Strata engine manifest has an invalid member')
        declared.add(name)
        path=engine/name
        if not path.is_file() or path.is_symlink() or path.stat().st_size!=row['bytes']:
            raise ValueError('Strata engine member differs from its publisher manifest')
        with path.open('rb') as stream:
            if hashlib.file_digest(stream,'sha256').hexdigest()!=row['sha256']:
                raise ValueError('Strata engine member failed publisher verification')
    required={'strata','libcublas.so.13','libcublasLt.so.13','libcudart.so.13'}
    if not required<=declared:
        raise ValueError('Strata engine has an incomplete CUDA runtime')
    native = None
    if review.get('native_build'):
        from .strata_native_preparation import rebuild
        native = rebuild(review['native_build'], downloads, engine=engine, gguf_root=gguf_root,
            gguf_revision=pins[0], downloader=downloader, cancelled=cancelled, deadline=deadline,
            progress=progress, runner=runner, request_factory=request_factory,
            cancellation=cancellation, max_build_jobs=max_build_jobs)
        declared.update({'ar-native-build.json', 'publisher-engine-component.json'})
        if (engine/'publisher-BUILD.json').is_file():
            declared.add('publisher-BUILD.json')
        manifest=json.loads(read_bounded_bytes(engine/'engine-component.json',max_bytes=1024**2))
    from packaging.utils import canonicalize_name

    from .python_release_preparation import registry_requirements
    packages = {}
    for publisher_name, pin in bundle['installed'].items():
        name = canonicalize_name(publisher_name, validate=True)
        if name in packages and packages[name] != pin:
            raise ValueError('Strata control component has conflicting dependency pins for ' + name)
        packages[name] = pin
    requirements = registry_requirements(''.join(name + '==' + pin + '\n' for name, pin in sorted(packages.items())))
    if 'jsonschema' not in packages:
        requirements += 'jsonschema==4.26.0\n'
    inputs=directory/'inputs'
    python_tar=inputs/'python.tar.gz'
    support=inputs/'source-support.tar.gz'
    limit_bytes=4*1024**3
    total_bytes=total_files=0
    def add(output,path,name,*,data=None,executable=None):
        nonlocal total_bytes,total_files
        _check(cancelled,deadline)
        if data is None:
            if path.is_symlink():
                resolved=path.resolve(strict=True)
                if not any(resolved.is_relative_to(root) for root in (control,engine,gguf_root)):
                    raise ValueError('Strata component file link escaped its verified source')
                path=resolved
            if not path.is_file():
                raise ValueError('Strata normalized payload must contain regular files')
            info=output.gettarinfo(str(path),arcname=name)
            total_bytes+=info.size
        else:
            info=tarfile.TarInfo(name);info.size=len(data);total_bytes+=len(data)
        total_files+=1
        if total_bytes>limit_bytes or total_files>40000:
            raise ValueError('Strata normalized payload exceeds its preparation bounds')
        info.uid=info.gid=0;info.uname=info.gname='';info.mtime=0
        info.mode=0o755 if (executable if executable is not None else bool(info.mode&0o111)) else 0o644
        if data is not None:
            import io
            output.addfile(info,io.BytesIO(data))
        else:
            with path.open('rb') as stream:output.addfile(info,stream)
    stdlib_bins={'python','python3','python3.12','python3-config','python3.12-config','2to3','2to3-3.12',
        'idle3','idle3.12','pydoc3','pydoc3.12'}
    with tarfile.open(python_tar,'w:gz',compresslevel=1) as output:
        for path in sorted((control/'python').rglob('*')):
            if path.is_dir():continue
            relative=path.relative_to(control).as_posix()
            if '/site-packages/' in relative:continue
            if relative.startswith('python/bin/') and path.name not in stdlib_bins:continue
            add(output,path,relative)
    release={'schema_version':1,'release_version':review['release']['version'],'component_version':version,
        'control_version':review.get('control_version',version)}
    with tarfile.open(support,'w:gz',compresslevel=1) as output:
        for path in sorted(control.rglob('*')):
            if path.is_dir() or path.is_relative_to(control/'python'):continue
            add(output,path,'strata/source/'+path.relative_to(control).as_posix())
        for name in sorted(declared|{'engine-component.json'}):
            target='strata/native/lib/'+name if name.endswith(('.so','.so.13')) else 'strata/native/'+name
            add(output,engine/name,target,executable=name in {'strata','strata-q4-lite','strata-vision'} or name.startswith('strata-split-') or name.endswith(('.so','.so.13')))
        for path in sorted((gguf_root/'gguf-py').rglob('*')):
            if not path.is_dir():
                add(output,path,'strata/source/third_party/llama.cpp/'+path.relative_to(gguf_root).as_posix())
        add(output,gguf_root/'LICENSE','strata/source/third_party/llama.cpp/LICENSE')
        add(output,adapter,'strata/launcher.py')
        add(output,None,'strata/release.json',data=json.dumps(release,sort_keys=True).encode())
    launcher=(b'#!/bin/sh\nR=$(CDPATH= cd -- "$(/usr/bin/dirname -- "$0")/.." && pwd)\n'
        b'export PYTHONPATH="" PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 STRATA_KEEP_LEFTOVERS=1\n'
        b'exec "$R/runtime/python/bin/python3.12" -I -B "$R/runtime/strata/launcher.py" "$@"\n')
    return {'python_archive':python_tar,'support_archive':support,'python_version':bundle['python']['version'],
        'requirements':requirements,'required_packages':packages,'launcher':launcher,
        'native_notices':native['notices'] if native else b'',
        'auxiliary_download_bytes':gguf_archive.stat().st_size+(native['download_bytes'] if native else 0),
        'normalization':{'control_sha256':review['control_asset']['sha256'],'engine_sha256':review['asset']['sha256'],
            **({'native_build':native['proof']} if native else {}),
            'gguf_source_revision':pins[0],'gguf_source_sha256':_digest_file(gguf_archive),
            'engine_version':version,'control_version':review.get('control_version',version),'engine_build_id':manifest.get('build_id'),'normalized_files':total_files,
            'normalized_bytes':total_bytes,'vendor_site_packages_replaced_with_locked_wheels':True}}


def probe_installed_components(runtime, runner, *, timeout_seconds):
    """Check the known native/control entry points before selecting this pair."""
    runtime=Path(runtime)
    python=runtime/'python/bin/python3.12'
    source=runtime/'strata/source'
    # Upstream Strata 0.1.73 has an unescaped '% s' in its --help string passed
    # to printf(), causing SIGSEGV on --help; --version verifies dynamic linking
    # and binary execution cleanly across all Strata engine releases.
    commands=[[str(runtime/'strata/native/strata'),'--version']]
    if (runtime/'strata/native/strata-q4-lite').is_file():
        commands.append([str(runtime/'strata/native/strata-q4-lite'),'--version'])
    commands+=[
        [str(python),'-I','-B',str(source/name),'--help']
        for name in ('tools/iq_pack.py','tools/mtp_rt.py','serve/server.py')]
    deadline=time.monotonic()+min(timeout_seconds,120)
    results=[]
    for command in commands:
        remaining=int(deadline-time.monotonic())
        if remaining<1:
            raise RuntimeError('Strata component compatibility checks timed out; the previous runtime remains selected')
        result=runner.run('help-probe',command,cwd=runtime,timeout_seconds=remaining,
            environment_overrides={'LD_LIBRARY_PATH':str(runtime/'strata/native/lib'),
                'CUDA_VISIBLE_DEVICES':'', 'STRATA_GGUF_PY':str(source/'third_party/llama.cpp/gguf-py')})
        results.append(result.as_dict())
        if result.status!='completed' or result.returncode!=0:
            raise RuntimeError('The current Strata engine/control pair failed a compatibility check; inspect its preparation log. The previous runtime remains selected')
    return results

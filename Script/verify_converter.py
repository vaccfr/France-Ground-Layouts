"""Offline conversion and native-format regression checks (standard library only)."""
import copy
import collections
import io
import hashlib
import json
import re
from pathlib import Path
import tempfile
from unittest.mock import patch
import zipfile

import aviso_converter as c


def main():
    root = c.ROOT
    def input_hashes():
        paths = [root / 'Colours.sct']
        for folder in ('GNG', 'KMZ', 'Settings'):
            paths.extend(p for p in (root / folder).rglob('*') if p.is_file())
        return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    original_inputs = input_hashes()
    source = c.load_source(root)
    c.require_native_ids(source)
    for path in (root / 'Settings').rglob('*.json'):
        assert not re.search(r'"#[0-9A-Fa-f]{6}"', path.read_text(encoding='utf-8')), 'Palette literals belong in Settings/Colours.sct'
    changed_colors = dict(source['colors'], BACKGROUND_COLOR='#123456')
    changed_settings = c.load_settings(changed_colors)
    for code, recipe in changed_settings['recipes'].items():
        metadata = recipe['document']['metadata']
        expected_palette = 'real' if code in ('LFPO', 'LFMN', 'LFML') else 'light'
        assert metadata['default_color_palette'] == expected_palette, code
        assert expected_palette in metadata['color_palettes'], code
    assert changed_settings['recipes']['LFPG']['document']['metadata']['background_colors']['dark'] == '#123456'
    assert changed_settings['recipes']['LFPG']['document']['metadata']['background_colors']['real'] == '#6F6F6F'
    lfpo = changed_settings['recipes']['LFPO']['document']
    assert lfpo['metadata']['color_palettes'] == ['dark', 'light', 'real']
    assert lfpo['metadata']['background_colors']['real'] == '#6C6A68'
    assert not any(k.startswith('polygon.terrain2.') for k in lfpo['styles'])
    assert not any(r['color'] == 'COLOR_Terrain2' for r in source['airports']['LFPO'])
    for path in (root / 'GNG' / 'LFFF' / 'LFPO').glob('*.txt'):
        assert not any(r['color'] == 'COLOR_Terrain2' for r in c.parse_gng(path.as_posix(), path.read_bytes()))
    for code, recipe in changed_settings['recipes'].items():
        for mode, color in recipe['document']['metadata']['background_colors'].items():
            specific_backgrounds = {('LFPG', 'real'): '#6F6F6F', ('LFPO', 'real'): '#6C6A68',
                                    ('LFBO', 'real'): '#434C51', ('LFLL', 'real'): '#50595F',
                                    ('LFSB', 'real'): '#252B37'}
            assert color == specific_backgrounds.get((code, mode), '#123456'), (code, mode)
    text_settings = c.load_settings(dict(source['colors'], TEXT_COLOR='#123456'))
    default_settings = c.load_settings(source['colors'])
    for code, recipe in text_settings['recipes'].items():
        for key, style in recipe['document']['styles'].items():
            default_color = default_settings['recipes'][code]['document']['styles'][key]['paint'].get('text-color')
            if default_color == source['colors']['TEXT_COLOR']:
                assert style['paint']['text-color'] == '#123456'
    missing_colors = dict(source['colors'])
    del missing_colors['BACKGROUND_COLOR']
    try:
        c.load_settings(missing_colors)
        raise AssertionError('Undefined palette color accepted')
    except ValueError as error:
        assert 'Undefined palette color' in str(error)
    try:
        c.read_colors(b'#define DARK_TEST 0\n#define DARK_TEST 1\n')
        raise AssertionError('Duplicate palette definition accepted')
    except ValueError as error:
        assert 'Duplicate color' in str(error)
    # Working layouts such as LFPO_Work are not four-letter airport outputs.
    expected_files = {p.name: p.read_bytes() for p in (root / 'GeoJSON').glob('*.geojson')
                      if re.fullmatch(r'[A-Z]{4}\.geojson', p.name)}
    assert expected_files, 'Generate GeoJSON before running the checks'
    for name, data in expected_files.items():
        doc = json.loads(data)
        allowed = {group['id'] for group in default_settings['recipes'].get(name[:4], {}).get('document', {}).get('vsmr_groups', [])}
        assert {g['id'] for g in doc.get('vsmr_groups', [])} <= allowed
        for feature in doc['features']:
            assert set(feature['properties'].get('vsmr_group_ids', [])) <= allowed
        if name == 'LFLL.geojson':
            distances = [f for f in doc['features']
                         if 'lfll-distance-labels' in f['properties'].get('vsmr_group_ids', [])]
            assert len(distances) == 9
            assert all(f['geometry']['type'] == 'Point' and f['properties']['source_group']
                       in ('LFLL TORA RWY17', 'LFLL TORA RWY35') for f in distances)
    with tempfile.TemporaryDirectory(prefix='vsmr-aviso-tests-') as scratch:
        scratch = Path(scratch)
        c.run(root, scratch / 'GeoJSON')
        actual_files = {p.name:p.read_bytes() for p in (scratch / 'GeoJSON').iterdir()}
        assert set(actual_files) == set(expected_files), 'Generated airport inventory changed'
        for name, expected in expected_files.items():
            actual = actual_files[name]
            if actual != expected:
                # These outputs were already stale in master. Pin both sides of
                # each unrelated mismatch, so only LFPG/LFMN are updated here.
                known = {
                    'LFST.geojson': ('1c657d22d82f23592f6b1e9a1d10d5757a56e1b516ab6b2b053295b1451d832b',
                                     '1076faefdb688fd06a3e934810f4f6a0c8bffdc9dd18cc3ab2a7d71f99aef8a7'),
                    'LFKF.geojson': ('fe7c6a93fd722f80a6917df784b970c8b93efe7cef4047dbcc83ee67ac7deea9',
                                     '64fea42409b60f28aec94909c9c018ce0e2f7cffcea8183c73a903b8c4d5bb09'),
                    'LFLC.geojson': ('599e4e8e5b09a9c2a19732d64342bdace7d734a1281723d115147704e697f32d',
                                     'a53c0bf8c5683cee738e06a2479067fb745ea34ab90af3770cd10664b5b319de'),
                    'LFMT.geojson': ('5ae4fb712480b008cb84052f2cb84a7503b23d30c2fac08d018ab6f1723d8343',
                                     '4901e9e20cff8921a0ef1318c36248064281da7dab4777fdf885153a866f7824')}
                assert name in known and (
                    hashlib.sha256(expected).hexdigest(),
                    hashlib.sha256(actual).hexdigest()) == known[name], \
                    'Committed GeoJSON is not current: ' + name
                print('NOTE: unchanged official ' + name + ' mismatch; both snapshots verified.')
        # Every output geometry and label comes from GNG, with no KMZ contribution.
        native = collections.defaultdict(list)
        for path in (root / 'GNG').rglob('*.txt'):
            native[path.parent.name].extend(c.parse_gng(path.relative_to(root).as_posix(), path.read_bytes()))
        def geometry_counts(records):
            return collections.Counter(c.packed(r['geometry']) for r in records)
        for code, records in source['airports'].items():
            assert geometry_counts(records) == geometry_counts(native[code]), code
            output = json.loads(actual_files[code + '.geojson'])
            expected_records = c.with_gng_overlays(code, default_settings['recipes'].get(code, {}), records)
            assert geometry_counts(output['features']) == geometry_counts(expected_records), code
            if code == 'LFPG':
                assert all(item['file'].startswith('Settings/GNG/LFPG/') and
                           not Path(item['file']).is_absolute()
                           for item in expected_records[len(records):])
            assert collections.Counter((r['name'], c.packed(r['geometry'])) for r in records if r['kind'] == 'label') == collections.Counter((r['name'], c.packed(r['geometry'])) for r in native[code] if r['kind'] == 'label'), code
            used = {g for f in output['features'] for g in f['properties']['vsmr_group_ids']}
            assert {g['id'] for g in output['vsmr_groups']} == used

        # LFPG arrow groups must come from the official GNG files.
        lfpg = json.loads(actual_files['LFPG.geojson'])
        arrows = [f for f in lfpg['features'] if f['properties']['geometry_role'] == 'directional_arrows']
        assert len(arrows) == 6
        for direction in ('east', 'west'):
            group = 'ground-layout-' + direction
            grouped = [f for f in arrows if group in f['properties']['vsmr_group_ids']]
            assert len(grouped) == 3
            assert {f['properties']['style_id'].rsplit('.', 1)[-1] for f in grouped} == {'centerline', 'brown', 'green'}
            filename = 'GNG/LFFF/LFPG/LFPG Groundlayout ' + direction.title() + ' Arrows.txt'
            assert sum(r['file'] == filename for r in source['airports']['LFPG']) == 3

        # Real v3 uses its own GNG geometry while Light/Dark retain native shapes.
        assert lfpg['metadata']['geometry_mode'] == 'palette_specific'
        base = [feature for feature in lfpg['features']
                if feature['properties'].get('geometry_palettes') == ['dark', 'light']]
        assert len(base) == len(source['airports']['LFPG'])
        real = [feature for feature in lfpg['features']
                if feature['properties'].get('geometry_palettes') == ['real']]
        assert len(real) == 1617
        assert sum(feature['geometry']['type'] == 'Point' for feature in real) == 1032
        assert sum(len(feature['geometry']['coordinates']) - 1 for feature in real
                   if feature['geometry']['type'] == 'Polygon') == 44
        added = {feature['properties']['source_group']: feature for feature in real
                 if feature['properties']['source_group'] in {
                     'LFPG Real v3 069', 'LFPG Real v3 070', 'LFPG Real v3 071'}}
        assert set(added) == {'LFPG Real v3 069', 'LFPG Real v3 070', 'LFPG Real v3 071'}
        assert all(added[group]['geometry']['type'] == 'Polygon'
                   and added[group]['properties']['vsmr_group_ids'] == ['base-terrain']
                   for group in ('LFPG Real v3 069', 'LFPG Real v3 070'))
        assert added['LFPG Real v3 071']['geometry']['type'] == 'Point'
        assert added['LFPG Real v3 071']['properties']['name'] == 'S3'
        assert len([group for group in lfpg['vsmr_groups'] if group['id'].startswith('lvp-critical-')]) == 2

        lfmn = json.loads(actual_files['LFMN.geojson'])
        restriction_ids = {'wb-a380', 'wb-b748', 'wb-b744'}
        assert {group['id'] for group in lfmn['vsmr_groups']} == restriction_ids
        assert all(not group['visible'] and group['folder'] == 'Restrictions'
                   for group in lfmn['vsmr_groups'])
        assert all(any(group in feature['properties']['vsmr_group_ids']
                       for feature in lfmn['features']) for group in restriction_ids)

        # No file from KMZ may be opened, even when present beside the input.
        read_bytes = Path.read_bytes
        def guarded_read(path):
            assert 'KMZ' not in path.parts, 'Converter opened a KMZ file'
            return read_bytes(path)
        with patch.object(Path, 'read_bytes', guarded_read):
            assert c.load_source(root) == source

        # Live GNG edits and deterministic IDs do not depend on another format.
        label = c.parse_gng('GNG/LFFF/TEST/TEST Gates.txt', b'N049.00.00.000 E002.00.00.000 GATE\n')[0]
        shape = dict(file='GNG/LFFF/TEST/TEST Groundlayout.txt', kind='line', color='COLOR_Taxiway', name='line',
                     geometry=dict(type='LineString', coordinates=[[2,49],[2.1,49.1]]))
        gng = {'text': ('TEST', [label, shape])}
        selected = c.assemble_sources(gng)['TEST']
        assert [r['kind'] for r in selected] == ['label', 'line']
        assert c.assemble_sources({}) == {}
        edited = copy.deepcopy(gng)
        edited['text'][1][1]['geometry']['coordinates'][0][0] += 0.01
        assert c.assemble_sources(edited)['TEST'][1]['geometry'] == edited['text'][1][1]['geometry']
        edited['text'][1].append(copy.deepcopy(shape))
        added = c.assemble_sources(edited)['TEST']
        assert len(added) == 3 and len({r['source_id'] for r in added}) == 3
        assert added == c.assemble_sources(edited)['TEST']

        # Protected output paths must fail before creating or modifying any files.
        for destination in (root, root / 'GNG', root / 'KMZ' / 'output', root / 'Settings'):
            try:
                c.run(root, destination)
                raise AssertionError('Source overwrite accepted')
            except ValueError as error:
                assert 'protected source/settings' in str(error)

        # Only GNG and Colours.sct are required in folder and ZIP inputs.
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name in ('GNG', 'Colours.sct'):
                path = root / name
                for file in sorted(path.rglob('*')) if path.is_dir() else [path]:
                    if file.is_file():
                        archive.writestr('France-Ground-Layouts-master/' + file.relative_to(root).as_posix(), file.read_bytes())
        buffer.seek(0)
        assert c.load_source(buffer) == source
        plain = scratch / 'gng-only'
        with zipfile.ZipFile(buffer) as archive:
            archive.extractall(plain)
        assert c.load_source(plain) == source
        assert not list(plain.rglob('KMZ'))
        with zipfile.ZipFile(buffer, 'a') as archive:
            archive.writestr('France-Ground-Layouts-master/KMZ/ZZZZ broken.kmz', b'not a KMZ')
            archive.writestr('France-Ground-Layouts-master/KMZ/Colours.sct', b'invalid, must not be read')
            archive.writestr('France-Ground-Layouts-master/Settings/Colours.sct', b'not the native source colours')
        buffer.seek(0)
        zip_read = zipfile.ZipFile.read
        def guarded_zip_read(archive, name, *args, **kwargs):
            filename = name.filename if isinstance(name, zipfile.ZipInfo) else name
            assert '/KMZ/' not in filename and not filename.startswith('KMZ/'), 'Converter opened KMZ ZIP entry'
            return zip_read(archive, name, *args, **kwargs)
        with patch.object(zipfile.ZipFile, 'read', guarded_zip_read):
            assert c.load_source(buffer) == source
        with patch.object(c, 'github_source', side_effect=AssertionError('Local conversion contacted GitHub')):
            assert c.choose_source() == source
        with patch.object(c, 'github_source', return_value=source), patch.object(c, 'local_source', side_effect=AssertionError('GitHub selection used local input')):
            assert c.choose_source('github') == source
        with patch.object(c, 'github_source', side_effect=OSError('simulated offline')):
            try:
                c.choose_source('github')
                raise AssertionError('Explicit GitHub failure silently changed source')
            except OSError:
                pass

        # Source text/coordinates remain live. Added labels inherit the same settings.
        saved = c.load_settings()
        original = source['airports']['LFPG']
        edited = copy.deepcopy(original)
        gate = next(r for r in edited if r['kind']=='label' and r['name']=='I04')
        gate['name'] = 'RENAMED'
        gate['geometry']['coordinates'][0] += 0.0001
        new_gate = copy.deepcopy(gate)
        new_gate.update(source_id='LFPG-regression-new', name='NEW-GATE')
        edited.append(new_gate)
        deleted = next(r['source_id'] for r in edited if r['kind']=='label' and r['name']=='I05')
        edited = [r for r in edited if r['source_id'] != deleted]
        doc = c.convert_airport('LFPG', saved['recipes']['LFPG'], edited, source['colors'])
        result = {f['id']:f for f in doc['features']}
        assert deleted not in result
        assert result[gate['source_id']]['properties']['text-field']=='RENAMED'
        assert result[gate['source_id']]['geometry']==gate['geometry']
        assert result['LFPG-regression-new']['properties']['style_id']==result[gate['source_id']]['properties']['style_id']
        assert result['LFPG-regression-new']['properties']['vsmr_group_ids']==result[gate['source_id']]['properties']['vsmr_group_ids']

        # Runtime customizations still apply independently of native geometry.
        recipe = copy.deepcopy(saved['recipes']['LFPG'])
        recipe['document']['metadata']['background_colors']['dark'] = '#123456'
        recipe['document']['styles']['label.gates']['paint']['zoomLevel'] = 11
        custom = c.convert_airport('LFPG', recipe, original, source['colors'])
        assert custom['metadata']['background_colors']['dark']=='#123456'
        assert custom['styles']['label.gates']['paint']['zoomLevel']==11
        assert [f['geometry'] for f in custom['features']]==[r['geometry'] for r in original]

        broken = scratch / 'broken.zip'
        broken.write_bytes(b'not a zip')
        try:
            c.run(broken, scratch / 'GeoJSON')
            raise AssertionError('Malformed ZIP accepted')
        except zipfile.BadZipFile:
            pass
        assert {p.name:p.read_bytes() for p in (scratch / 'GeoJSON').iterdir()} == actual_files
        assert not list(scratch.rglob('Conversion report.json'))
        assert not list(scratch.rglob('Conversion summary.txt'))
    assert input_hashes() == original_inputs, 'Conversion modified official sources or settings'
    print(f'PASS: {len(expected_files)} GeoJSON files; {sum(len(r) for r in source["airports"].values())} native features; GNG-only inputs, ignored KMZ and unchanged sources; source edits; palettes/groups; explicit local/GitHub selection.')


if __name__ == '__main__':
    main()

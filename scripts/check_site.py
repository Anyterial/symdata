#!/usr/bin/env python3
"""Check generated content and built HTML against the supplied scientific data.

Run after generation and Hugo: ``python3 scripts/check_site.py public``.
Only the Python standard library is required.
"""

import gzip
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

from generate_hall_pages import HUGO_ROOT


class Page(HTMLParser):
    """Collect table cells by section and local links from rendered HTML."""

    def __init__(self, path):
        super().__init__()
        self.section = None
        self.tables = defaultdict(list)
        self.links = set()
        self.row = None
        self.cell = None
        self.feed(path.read_text())

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'data-section-body' in attrs:
            self.section = attrs['data-section-body']
        for key in ('href', 'src'):
            if attrs.get(key):
                self.links.add(attrs[key])
        if tag == 'tr':
            self.row = []
        elif tag == 'td':
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == 'td' and self.cell is not None:
            self.row.append(' '.join(''.join(self.cell).split()))
            self.cell = None
        elif tag == 'tr' and self.row:
            self.tables[self.section].append(self.row)
            self.row = None


def read_data(name):
    """Read a copied gzipped dataset."""
    with gzip.open(HUGO_ROOT / 'static/data' / name) as stream:
        return json.load(stream)


def page_key(hm_entry):
    """Page key (URL slug) of an H-M entry, as in generate_hall_pages._hm_entry_slug."""
    return hm_entry.replace(' ', '').replace('/', ':')


def embedding_key(g, h, transform):
    """Identify an embedding by its pages, index, origin, conjugacy class and Wyckoff letter pairs."""
    return (g, h, transform['index'], tuple(tuple(row) for row in transform['matrix']), tuple(transform['vector']),
            transform['conjugacy_class'], transform['n_conjugate_subgroups'], tuple(sorted(transform['pairs'])))


def apply(matrix, shift, point):
    """Evaluate an exact affine map on a fractional-coordinate column."""
    return [sum(Fraction(x) * y for x, y in zip(row, point)) + Fraction(p)
            for row, p in zip(matrix, shift)]


def main():
    """Verify all page records, embedding multiplicities, and rendered links."""
    site = Path(sys.argv[1] if len(sys.argv) > 1 else 'public').resolve()
    base_path = urlsplit(sys.argv[2]).path.rstrip('/') if len(sys.argv) > 2 else ''
    basics = read_data('symmetry_basics_hm_entry.json.gz')
    transforms = read_data('transformations_hm_entry.json.gz')['data']['transformations_per_hm_entry']
    records = basics['data']['spacegroups_per_hm_entry']
    entries = {page_key(row['hm_entry']): row for row in records}
    rows_by_page = {page_key(row['hm_entry']): row for row in transforms}
    assert len(entries) == len(records) == len(rows_by_page) == 530 and set(entries) == set(rows_by_page)
    primary = {hall: page_key(records[pos]['hm_entry'])
               for hall, pos in basics['indicies']['index_hall_entry_to_spacegroups_per_hm_entry'].items()}
    pages_by_hall = defaultdict(list)
    for key, entry in entries.items():
        pages_by_hall[entry['hall_entry']].append(key)
    std_maps = {key: row['hall_to_it_std_transform']['affine_transformation'] for key, row in rows_by_page.items()}

    def primary_to_label(key):
        """Primary-label Wyckoff letters -> those of the label of page ``key`` (identity for a primary page)."""
        main = primary[entries[key]['hall_entry']]
        if key == main:
            return {letter['letter']: letter['letter'] for letter in entries[key]['wyckoff']}
        (other,) = [o for o in entries[key]['setting_alias_wyckoff_letters'] if o['hm_entry'] == entries[main]['hm_entry']]
        return {pair['alias_letter']: pair['letter'] for pair in other['letters']}

    # Every Bärnighausen transform is a maximal subgroup of its source page,
    # with the target named by Hall entry and shown on the page of its primary
    # label, and a minimal supergroup of every label page of the target, whose
    # child letters are relabelled to that page's label.
    expected_out, expected_in = Counter(), Counter()
    seen = set()
    for g, row in rows_by_page.items():
        for group in row['baernighausen']:
            h_hall = group['target_hall_entry']
            if entries[g]['it_number'] == entries[primary[h_hall]]['it_number']:
                continue
            for transform in group['transforms']:
                signature = (g, h_hall, json.dumps(transform, sort_keys=True))
                if signature in seen:
                    continue
                seen.add(signature)
                affine = transform['affine_transformation']
                for h in [primary[h_hall], *[page for page in pages_by_hall[h_hall] if page != primary[h_hall]]]:
                    letters = primary_to_label(h)
                    record = {**transform, 'matrix': affine['matrix'], 'vector': affine['vector'],
                              'pairs': [(split_group['parent'], letters[split['letter']])
                                        for split_group in transform['wyckoff_splitting'] for split in split_group['splits']]}
                    if h == primary[h_hall]:
                        expected_out[embedding_key(g, h, record)] += 1
                    expected_in[embedding_key(g, h, record)] += 1

    outgoing, incoming = Counter(), Counter()
    links = set()
    page_files = {key.replace(':', '~') + '.md': key for key in entries}
    assert {p.name for p in (HUGO_ROOT / 'content/hm').glob('*.md')} == set(page_files), 'Stale or missing H-M entry pages'
    for file_name, key in page_files.items():
        source = entries[key]
        page = json.loads((HUGO_ROOT / 'content/hm' / file_name).read_text())
        assert page['page_key'] == key and page['url'] == f'/hm/{key}/' and page['hall_key'] == source['hall_entry']
        assert page['n_symops'] == len(source['symops'])
        assert len(page['symops_mod_centering']) * source['n_centering_translations'] == source['n_symops']
        assert page['hm_universal'] == page['hm_universal_unicode'] == source['hm_cctbx_universal']
        for actual, raw in zip(page['symops_mod_centering'], source['symops_mod_centering']):
            assert actual['xyz'] == raw['affine_transformation']['xyz']
        assert [wp['letter'] for wp in page['wyckoff']] == [wp['letter'] for wp in source['wyckoff']]
        assert page['field_doc_urls']['symops'].endswith('/spacegroups/symops')
        assert page['transform_convention'] == rows_by_page[key]['hall_to_it_std_transform']['transform_convention']
        assert page.get('setting_alias_wyckoff_letters') == source.get('setting_alias_wyckoff_letters')
        assert [other['page_key'] for other in page['other_labels']] == [
            page_key(other['hm_entry']) for other in source.get('setting_alias_wyckoff_letters', [])]
        isomorphic = rows_by_page[key]['isomorphic_subgroups']['items']
        assert sorted(item['is_maximal'] for item in page['cell_commensurator']) == sorted(item['is_maximal'] for item in isomorphic)
        own_letters = {wp['letter'] for wp in source['wyckoff']}
        for item in page['cell_commensurator']:
            assert all(split['g_wp'] in own_letters and split['h_wp'] in own_letters for split in item['wyckoff_rows'])
        for field, counter, forward in (('maximal_subgroup_mappings', outgoing, True), ('minimal_supergroup_mappings', incoming, False)):
            for mapping in page[field]:
                g, h = (key, mapping['page_key']) if forward else (mapping['page_key'], key)
                record = {**mapping, 'matrix': mapping['transformation_matrix'], 'vector': mapping['origin_shift'],
                          'pairs': [(split['g_wp'], split['h_wp']) for split in mapping['wyckoff_rows']]}
                counter[embedding_key(g, h, record)] += 1
                parent_branches = {wp['letter']: wp['first_orbit'] for wp in entries[g]['wyckoff']}
                for split in mapping['wyckoff_rows']:
                    assert split['g_first_orbit_xyz'] == parent_branches[split['g_wp']]
        # The same physical point must agree via STD and via the composed setting map.
        for mapping in page['setting_transforms']:
            a, b = std_maps[key], std_maps[mapping['page_key']]
            for q in ([Fraction(0)] * 3, [Fraction(1, 7), Fraction(2, 11), Fraction(3, 13)]):
                current = apply(a['matrix'], a['vector'], q)
                target = apply(b['matrix'], b['vector'], q)
                assert apply(mapping['transformation_matrix'], mapping['origin_shift'], current) == target
        rendered = Page(site / 'hm' / key / 'index.html')
        links.update(rendered.links)
        assert len(rendered.tables['symops']) == source['n_pointgroup_symops']
        assert [row[1] for row in rendered.tables['symops']] == [op['affine_transformation']['xyz'] for op in source['symops_mod_centering']]
        assert len(rendered.tables['wyckoff']) == len(source['wyckoff'])
        for actual, wp in zip(rendered.tables['wyckoff'], sorted(source['wyckoff'], key=lambda wp: (not wp['letter'].islower(), wp['letter'].lower(), wp['letter']))):
            assert actual[:3] == [wp['letter'], str(wp['multiplicity']), wp['sitesym']]
            assert actual[3] == ' '.join(f"({op['xyz']})" for op in wp['orbit_mod_centering'])
        for actual, plane in zip(rendered.tables['harker'], source['harker_planes']):
            assert actual[1:] == [plane['algebraic'], ', '.join(map(str, plane['normal'])), ', '.join(plane['point'])]
        assert len(rendered.tables['harker']) == len(source['harker_planes'])
        normalizers = rows_by_page[key]
        euclidean = normalizers['euclidean_normalizer']['symops_mod_centering']
        affine = normalizers['affine_normalizer']['symops']
        normalizer_rows = rendered.tables['normalizer']
        for actual, op in zip(normalizer_rows, euclidean):
            assert actual[1] == op['affine_transformation']['xyz']
            assert actual[3] == str(op['sense'])
            assert actual[6] == ', '.join(op['origin_shift'])
            assert actual[9] == ', '.join(op['affine_transformation']['vector'])
        for actual, op in zip(normalizer_rows[len(euclidean):], affine):
            assert actual[1] == str(op['coset_id'])
            assert actual[2] == op['affine_transformation']['xyz']
            assert actual[5] == ('Yes' if op['affine_transformation']['is_orthogonal'] else 'No')
        assert len(normalizer_rows) == len(euclidean) + len(affine) + len(normalizers['continuous_normalizer']['basis_vectors'])

    assert outgoing == expected_out, f'Outgoing embeddings differ: missing {expected_out - outgoing}, extra {outgoing - expected_out}'
    assert incoming == expected_in, f'Incoming embeddings differ: missing {expected_in - incoming}, extra {incoming - expected_in}'

    # A Hall setting with several labels has a page listing them; the others redirect.
    ambiguous = {hall: pages for hall, pages in pages_by_hall.items() if len(pages) > 1}
    assert {p.stem for p in (HUGO_ROOT / 'content/hall').glob('*.md')} == set(ambiguous), 'Stale or missing Hall pages'
    for hall, pages in ambiguous.items():
        rendered = Page(site / 'hall' / hall / 'index.html')
        links.update(rendered.links)
        label_links = {unquote(urlsplit(link).path) for link in rendered.links}
        assert {f'{base_path}/hm/{key}/' for key in pages} <= label_links, hall
        assert len(rendered.tables[None]) == len(pages)

    pg_index = json.loads((HUGO_ROOT / 'static/data/pointgroup_index.json').read_text())
    slugs = {row['hm_symbol']: row['slug'] for row in pg_index}
    assert {p.stem for p in (HUGO_ROOT / 'content/pointgroup').glob('*.md')} == {'_index', *slugs.values()}
    for source in basics['data']['pointgroups']:
        rendered = Page(site / 'pointgroup' / slugs[source['hm_symbol']] / 'index.html')
        links.update(rendered.links)
        assert len(rendered.tables['symops']) == source['order']
        for actual, raw in zip(rendered.tables['conjugacy'], source['conjugacy_classes']):
            assert actual[2] == str(raw['representative'] + 1)
            assert actual[5] == ', '.join(str(i + 1) for i in raw['members'])
        for section, field in (('char_real', 'character_table_real'), ('char_complex', 'character_table_complex')):
            rows = rendered.tables[section]
            assert len(rows) == len(source[field])
            assert len({row[0] for row in rows}) == len(rows), (source['hm_symbol'], 'Ambiguous irrep labels')
            assert all('map[' not in cell for row in rows for cell in row)
        assert rendered.tables['symops'][0][5] == '0', 'Zero rotation sense must not be missing'

    for path in (site / 'index.html', site / 'pointgroup/index.html'):
        links.update(Page(path).links)
    for link in links:
        url = urlsplit(link)
        if url.scheme or url.netloc or not url.path:
            continue
        path = unquote(url.path)
        assert path.startswith(base_path + '/'), f'Link escaped site base: {link}'
        target = site / path[len(base_path):].lstrip('/')
        if url.path.endswith('/'):
            target /= 'index.html'
        assert target.is_file(), f'Broken local link: {link}'

    def redirects_to(alias, key):
        redirect = Page(site / alias.strip('/') / 'index.html')
        assert f'{base_path}/hm/{key}/' in {unquote(urlsplit(link).path) for link in redirect.links}, (alias, key)

    aliases = 0
    for hall, pages in pages_by_hall.items():
        if len(pages) == 1:
            redirects_to(f'/hall/{hall}/', pages[0])
            aliases += 1
    for prefix, index in (('itn', 'index_it_number_to_std_spacegroups_per_hm_entry'), ('nc', 'index_setting_it_nc_to_spacegroups_per_hm_entry')):
        for alias_key, pos in basics['indicies'][index].items():
            redirects_to(f'/{prefix}/{alias_key}/', page_key(records[pos]['hm_entry']))
            aliases += 1
    print(f'Checked {len(entries)} H-M entry pages, {len(ambiguous)} Hall pages with several labels, {len(slugs)} point-group pages, '
          f'{sum(expected_out.values())} embeddings out and {sum(expected_in.values())} in, and all {aliases} redirect aliases.')


if __name__ == '__main__':
    main()

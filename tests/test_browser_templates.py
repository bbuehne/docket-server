"""The review page's four ways of laying files out, in a real browser with a real
Eponine and a real Havresac."""

from __future__ import annotations

import io
import re
import struct
import zlib
from pathlib import Path
from typing import Any

import httpx2
import pytest

pytest.importorskip('playwright')

from playwright.sync_api import expect  # noqa: E402

from test_browser import sign_in  # noqa: E402
from test_browser_files import both, Both, described, sound, upload  # noqa: E402, F401
from test_browser_votes import answers  # noqa: E402

BUNDLE = 't' * 32


def picture(red: int, green: int, blue: int, width: int = 640, height: int = 400) -> bytes:
    def part(name: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + name + data + struct.pack('>I', zlib.crc32(name + data))
    rows = (b'\0' + bytes((red, green, blue)) * width) * height
    return (b'\x89PNG\r\n\x1a\n' + part(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + part(b'IDAT', zlib.compress(rows)) + part(b'IEND', b''))


def document(words: str) -> bytes:
    """A PDF of one page."""
    drawn = f'BT /F1 40 Tf 60 700 Td ({words}) Tj ET'.encode()
    parts = [b'<< /Type /Catalog /Pages 2 0 R >>', b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
             b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>',
             b'<< /Length %d >>\nstream\n%s\nendstream' % (len(drawn), drawn),
             b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>']
    out, starts = io.BytesIO(b''), []
    out.write(b'%PDF-1.4\n')
    for number, part in enumerate(parts, 1):
        starts.append(out.tell())
        out.write(b'%d 0 obj\n%s\nendobj\n' % (number, part))
    table = out.tell()
    out.write(b'xref\n0 6\n0000000000 65535 f \n' + b''.join(b'%010d 00000 n \n' % at for at in starts))
    out.write(b'trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n' % table)
    return out.getvalue()


COLOURS = [(15, 118, 110), (30, 58, 138), (124, 45, 18), (88, 28, 135), (20, 83, 45)]
PICTURES = [(f'Picture {at + 1}', 'image/png', picture(*colour)) for at, colour in enumerate(COLOURS)]


def review(both: Both, page: Any, files: list[tuple[str, str, bytes]], size: tuple[int, int] = (1400, 900), **asks: Any) -> str:  # noqa: F811
    """A question's review page, opened by its address."""
    made = [(described(label, kind, data), data) for label, kind, data in files]
    upload(both, BUNDLE, made)
    item = {'id': 'q1', 'kind': 'question', 'title': 'Which cover works best?', 'status': 'open', 'meta': {}, 'content': {
        'options': [label for label, _, _ in files], 'files': {'bundle': BUNDLE, 'digest': 'sha256-4mib', **asks, 'items': [
            {name: one[name] for name in ('label', 'type', 'size', 'digest')} for one, _ in made]}}}
    with httpx2.Client(base_url=both.url, headers=both.key) as http:
        target = http.post('/v1/targets', json={'tool': 'cc-docket', 'session': 's1', 'name': 'covers', 'cwd': 'c',
                                                'root': 'r', 'machine': 'm'}).json()['target']
        http.put(f'/v1/targets/{target}/items', json={'items': [item]}).raise_for_status()
    page.set_viewport_size({'width': size[0], 'height': size[1]})
    page.set_default_timeout(8000)
    sign_in(page, both)
    page.locator('.item-row').wait_for()
    page.goto(f'{both.url}/docket?vote={target}/q1')
    page.locator('.reviewed .file').first.wait_for(state='attached')
    return target


def boxes(page: Any) -> list[dict[str, float]]:
    return [one.bounding_box() for one in page.locator('.reviewed .file:not([hidden])').all()]


def test_a_gallery_sets_pictures_side_by_side_with_send_in_sight(both: Both, page: Any, tmp_path: Path) -> None:  # noqa: F811
    target = review(both, page, PICTURES, vote='one', comments=True)
    expect(page.locator('.reviewed')).to_have_attribute('data-layout', 'gallery')
    page.locator('.file img').nth(1).wait_for()
    first, second, *_ = boxes(page)
    assert first['y'] == second['y'] and second['x'] > first['x'] and first['width'] > 350
    expect(page.get_by_role('button', name='Send to Claude')).to_be_in_viewport()
    expect(page.get_by_role('button', name='Sign out')).to_be_hidden()
    page.locator('.file', has_text='Picture 2').get_by_role('button', name='Choose this one').click()
    page.get_by_label('Comment on Picture 2').fill('Best light')
    page.screenshot(path=str(tmp_path / 'gallery.png'))
    page.get_by_role('button', name='Send to Claude').click()
    page.get_by_text('Waiting for the session to take it').wait_for()
    [answer] = answers(both, target)
    assert (answer['body']['choices'], answer['body']['text']) == (['Picture 2'], 'About Picture 2: Best light')


def test_a_phone_gets_one_column(both: Both, page: Any, tmp_path: Path) -> None:  # noqa: F811
    review(both, page, PICTURES[:3], size=(360, 800), vote='each', comments=True)
    page.locator('.file img').first.wait_for()
    first, second, _ = boxes(page)
    assert second['y'] > first['y'] and first['x'] == second['x']
    assert page.evaluate('document.documentElement.scrollWidth') <= 360
    page.screenshot(path=str(tmp_path / 'phone.png'), full_page=True)


def test_two_pictures_can_be_switched_in_the_same_place(both: Both, page: Any, tmp_path: Path) -> None:  # noqa: F811
    review(both, page, PICTURES[:2], vote='one', comments=True)
    page.locator('.file img').nth(1).wait_for()
    assert len({box['y'] for box in boxes(page)}) == 1, 'side by side to begin with'
    page.get_by_label('Comment on Picture 1').fill('Kept')
    page.get_by_role('button', name='One at a time').click()
    expect(page.locator('.file:not([hidden])')).to_have_count(1)
    [one] = boxes(page)
    page.get_by_role('button', name='Picture 2', exact=True).click()
    expect(page.locator('.file:not([hidden]) .file-name')).to_contain_text('Picture 2')
    page.wait_for_timeout(300)
    expect(page.locator('.file:not([hidden])').get_by_role('button', name='Choose this one')).to_be_in_viewport()
    [other] = boxes(page)
    assert (one['x'], one['y'], one['width']) == (other['x'], other['y'], other['width'])
    page.screenshot(path=str(tmp_path / 'compare.png'))
    page.get_by_role('button', name='Side by side').click()
    expect(page.get_by_label('Comment on Picture 1')).to_have_value('Kept')


def test_starting_one_recording_stops_the_other(both: Both, page: Any, tmp_path: Path) -> None:  # noqa: F811
    review(both, page, [(f'Voice {at}', 'audio/wav', sound(20)) for at in (1, 2)], vote='one')
    expect(page.locator('.reviewed')).to_have_attribute('data-layout', 'listen')
    page.locator('.file audio').nth(1).wait_for()
    is_playing = "one => !one.paused"
    page.locator('.file audio').nth(0).evaluate('one => { one.muted = true; return one.play(); }')
    assert page.locator('.file audio').nth(0).evaluate(is_playing)
    page.locator('.file audio').nth(1).evaluate('one => { one.muted = true; return one.play(); }')
    page.wait_for_timeout(200)
    assert [page.locator('.file audio').nth(at).evaluate(is_playing) for at in (0, 1)] == [False, True]
    page.screenshot(path=str(tmp_path / 'listen.png'))


def test_documents_are_read_one_at_a_time(both: Both, page: Any, tmp_path: Path) -> None:  # noqa: F811
    review(both, page, [(name, 'application/pdf', document(name)) for name in ('Draft A', 'Draft B')], vote='one', comments=True)
    expect(page.locator('.file:not([hidden])')).to_have_count(1)
    expect(page.locator('.file:not([hidden]) .reader a')).to_have_attribute('href', address_of_a_file(both))
    page.get_by_role('button', name='Draft B', exact=True).click()
    expect(page.locator('.file:not([hidden]) .file-name')).to_contain_text('Draft B')
    page.locator('.file:not([hidden])').get_by_role('button', name='Choose this one').click()
    expect(page.get_by_text('You chose Draft B')).to_be_visible()
    if page.evaluate('navigator.pdfViewerEnabled'):   # Not in the browser these tests usually run in.
        expect(page.locator('.file:not([hidden]) iframe')).to_be_visible()
        page.wait_for_timeout(1500)
    page.screenshot(path=str(tmp_path / 'read.png'))


def address_of_a_file(both: Both) -> Any:  # noqa: F811

    return re.compile(re.escape(f'{both.files}/f/{BUNDLE}/'))


@pytest.mark.parametrize(('asked', 'drawn'), [('listen', 'listen'), ('compare', 'compare'), ('no-such', 'gallery')])
def test_the_tool_may_say_how_and_what_it_cannot_say_is_passed_over(both: Both, page: Any, asked: str, drawn: str) -> None:  # noqa: F811
    review(both, page, PICTURES[:3], vote='each', layout=asked)
    expect(page.locator('.reviewed')).to_have_attribute('data-layout', drawn)

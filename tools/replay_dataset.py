"""Replay labeled images through the real classifier; produce a local HTML gallery."""
import argparse
import csv
import html
import json
from pathlib import Path
import time

import cv2
from small_item_classifier.config import load_config
from small_item_classifier.operational_profile import import_profile, load_document
from small_item_classifier.runtime import make_classifier, classify_frame
from small_item_classifier.production_history import active_crop

EXTENSIONS = {'.png', '.jpg', '.jpeg', '.bmp', '.webp'}


def replay(dataset, profile, output, labels):
    cfg, _, name = import_profile(load_document(profile), load_config())
    if cfg['classifier']['backend'] == 'remote_vlm':
        raise ValueError('remote_vlm is not an offline backend')
    classifier = make_classifier(cfg['classifier'], search_roi=cfg['roi'])
    files = sorted(p for p in dataset.glob('*/*') if p.is_file() and p.suffix.lower() in EXTENSIONS)
    if not files:
        raise ValueError('expected dataset/<label>/<image>')
    allowed = {0, *(row['id'] for row in cfg['classifier']['classes'])}
    if any(type(v) is not int or v not in allowed for v in labels.values()):
        raise ValueError('label mapping must contain configured class IDs or zero')
    if any(p.parent.name not in labels for p in files):
        raise ValueError('missing folder in label mapping')
    output.mkdir(parents=True, exist_ok=True)
    (output/'images').mkdir(exist_ok=True)
    records, tiles = [], []
    for i, path in enumerate(files):
        bgr = cv2.imread(str(path))
        if bgr is None:
            raise ValueError(f'cannot decode {path}')
        rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
        t0 = time.perf_counter()
        result = classify_frame(classifier, rgb, cfg)
        elapsed = (time.perf_counter()-t0)*1000
        details = result.details
        expected = labels[path.parent.name]
        roi = active_crop(cfg, classifier)
        marked = bgr.copy()

        def rectangle(box, color, thickness):
            if box is not None:
                x, y, w, h = map(int, box)
                if w > 0 and h > 0:
                    cv2.rectangle(marked, (x, y), (x+w-1, y+h-1), color, thickness)

        rectangle(roi, (0,255,255), 2)
        for box in details.get('foreground_bboxes', []):
            rectangle(box, (0,0,255) if not result.class_id else (0,180,0), 3)
        rectangle(details.get('bbox'), (255,255,0), 2)
        stem = f'{i:04d}'
        if not cv2.imwrite(str(output/'images'/f'{stem}.jpg'), marked):
            raise OSError('could not write annotation')
        if not cv2.imwrite(str(output/'images'/f'{stem}-original.jpg'), bgr):
            raise OSError('could not write original')
        row = dict(source=str(path.relative_to(dataset)), expected=expected, predicted=result.class_id,
                   label=result.label, score=result.score, elapsed_ms=round(elapsed, 3), details=details)
        records.append(row)
        title = html.escape(f"{row['source']} | expected {expected}, predicted {result.class_id}")
        style = 'ok' if expected == result.class_id else 'bad'
        metadata = html.escape(json.dumps(details, indent=2))
        tiles.append(f'<article class="{style}"><a href="images/{stem}.jpg"><img loading="lazy" src="images/{stem}.jpg"></a><b>{title}</b><p>Score {result.score:.3f} | {elapsed:.2f} ms | <a href="images/{stem}-original.jpg">Original</a></p><details><summary>Detection metadata</summary><pre>{metadata}</pre></details></article>')
    correct = sum(r['expected'] == r['predicted'] for r in records)
    wrong = sum(r['expected'] != r['predicted'] and r['predicted'] != 0 for r in records)
    summary = dict(profile=name, count=len(records), correct=correct, wrong_nonzero=wrong, records=records)
    (output/'results.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
    with (output/'results.csv').open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(records[0])); writer.writeheader(); writer.writerows(records)
    heading = html.escape(name)
    page = f'<!doctype html><meta charset="utf-8"><title>{heading}</title><style>body{{font:15px system-ui;margin:20px;background:#222;color:#eee}}main{{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:12px}}article{{border:2px solid #686;padding:8px;overflow-wrap:anywhere}}article.bad{{border-color:#e65}}img{{width:100%}}a{{color:#9df}}pre{{white-space:pre-wrap}}</style><h1>{heading}</h1><p>{correct}/{len(records)} correct; {wrong} wrong nonzero. Yellow: ROI; green/red: geometry guard; cyan: actual classifier bbox (if provided).</p><main>{"".join(tiles)}</main>'
    (output/'index.html').write_text(page, encoding='utf-8')
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('dataset', type=Path); p.add_argument('--profile', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True); p.add_argument('--labels', type=Path, required=True)
    args = p.parse_args()
    report = replay(args.dataset, args.profile, args.output, json.loads(args.labels.read_text()))
    print(f"{report['correct']}/{report['count']} correct; {report['wrong_nonzero']} wrong nonzero. Gallery: {args.output/'index.html'}")


if __name__ == '__main__':
    main()

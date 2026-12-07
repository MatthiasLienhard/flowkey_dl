import argparse
import sys
from pathlib import Path

from PIL import Image

from flowkey_dl.flowkey_dl import FlowkeyError, save_pdf
from flowkey_dl.flowkey_dl_capture import load_sheet
from flowkey_dl.layout import layout_sheet


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Sheet Music downloader for flowkey")
    parser.add_argument(
        "source",
        help="A capture file saved by browser/capture.js, or a sheet image "
             "url (https://cdn.flowkey.com/.../0.png)")
    parser.add_argument(
        "output_path", nargs="?",
        help="Output path for pdf (default: the capture's name, or output.pdf)")
    parser.add_argument("-t", "--title",
                        help="Title of the song (default: the song's name "
                             "from the capture; -t \"\" for none)")
    parser.add_argument("-a", "--artist", default="",
                        help="Artist of the song")
    parser.add_argument("-s", "--scale", type=float,
                        help="Size of the music: 1 is normal print size, 1.2 is "
                             "20%% bigger (default: as big as fits without "
                             "adding pages)")
    parser.add_argument("-m", "--measures",
                        help="Measures to keep, e.g. 1,3,5-10")
    parser.add_argument("--break-at", dest="break_measures",
                        help="Start a new line at these measures, e.g. 9,17")
    parser.add_argument("--no-break-at", dest="nobreak_measures",
                        help="Never start a new line at these measures")
    parser.add_argument("--landscape", action="store_true",
                        help="A4 landscape instead of portrait")
    parser.add_argument("--no-repeat-clefs", action="store_true",
                        help="Do not repeat the clefs at the start of each line")
    parser.add_argument("--png", help="Also save the joined strip as this PNG")
    args = parser.parse_args(argv)

    if args.scale is not None and args.scale <= 0:
        parser.error("--scale must be above 0")
    try:
        image, title, artist, warnings = load_sheet(args.source)
    except FlowkeyError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)

    output = args.output_path
    if not output:
        src = Path(args.source)
        output = src.with_suffix(".pdf").name if src.suffix == ".json" else "output.pdf"
    width, height = (3508, 2480) if args.landscape else (2480, 3508)
    try:
        if args.png:
            Image.fromarray(image).save(args.png)
        pages = layout_sheet(
            image, title if args.title is None else args.title,
            args.artist or artist or "", width=width, height=height,
            scale=args.scale, sel_measures=args.measures,
            break_measures=args.break_measures,
            nobreak_measures=args.nobreak_measures,
            repeat_clefs=not args.no_repeat_clefs)
        save_pdf(pages, output)
    except OSError as e:
        print(f"error: cannot write {e.filename or output}: {e.strerror or e}",
              file=sys.stderr)
        return 1
    print(f"saved {len(pages)} page(s) to {output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

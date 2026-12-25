"""The mark that tells a picture made with AI from a photo.

It is the digital source type of the IPTC, written as XMP into the file itself: that is
where search engines, and laws, look for it. A picture without AI in it has no mark.
"""

from io import BytesIO
from threading import BoundedSemaphore
from typing import Any

from PIL import Image

from common.images import FORMATS
from content.files import put_on_white, write_picture
from content.models import PostPhoto

JPEG_START = b"\xff\xd8"
JFIF = b"\xff\xe0"
FIRST_OF_PICTURE = b"\xff\xda"
XMP_HEADER = b"http://ns.adobe.com/xap/1.0/\x00"
QUALITY = 90
COPYING = BoundedSemaphore(2)
SOURCE_TYPES = {
    PostPhoto.Origin.GENERATED: "trainedAlgorithmicMedia",
    PostPhoto.Origin.SCENE: "compositeWithTrainedAlgorithmicMedia",
}
PACKET = (
    '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
    '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
    '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
    '<rdf:Description rdf:about="" '
    'xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/">'
    "<Iptc4xmpExt:DigitalSourceType>"
    "http://cv.iptc.org/newscodes/digitalsourcetype/{source_type}"
    "</Iptc4xmpExt:DigitalSourceType>"
    "</rdf:Description></rdf:RDF></x:xmpmeta>"
    '<?xpacket end="w"?>'
)


def get_mark(*, origin: str) -> bytes:
    """Return the XMP for a picture of this origin, empty for one without AI in it."""
    source_type = SOURCE_TYPES.get(origin)
    return PACKET.format(source_type=source_type).encode() if source_type else b""


def put_mark(*, content: bytes, mark: bytes) -> bytes:
    """Return a stored picture with this mark in place of the one it has.

    A JPEG keeps its picture as it is, byte for byte. Another format becomes a JPEG when
    it gets a mark and is left alone when it gets none.
    """
    if not content.startswith(JPEG_START):
        return _write_jpeg(content, mark) if mark else content
    head = [JPEG_START]
    rest = len(JPEG_START)
    place = 1
    while content[rest : rest + 1] == b"\xff" and (
        content[rest : rest + 2] != FIRST_OF_PICTURE
    ):
        end = rest + 2 + int.from_bytes(content[rest + 2 : rest + 4])
        if content[rest : rest + 2] == JFIF:
            place = len(head) + 1
        if not content.startswith(XMP_HEADER, rest + 4):
            head.append(content[rest:end])
        rest = end
    if mark:
        body = XMP_HEADER + mark
        head.insert(place, b"\xff\xe1" + (len(body) + 2).to_bytes(2) + body)
    return b"".join(head) + content[rest:]


def make_copies(*, photo: PostPhoto, mark: bytes) -> None:
    """Make the copies of a photo that are missing, each with this mark in it.

    Two photos at most are copied at once: a large one takes up to 200 MB, and the
    worker has four threads.

    Raises:
        OSError: when the stored photo is missing or is not an image.
        ValueError: when it was deleted meanwhile.
    """
    with COPYING:
        for copy in list_copies(photo=photo):
            if mark:
                copy.generator.options = {**copy.generator.options, "xmp": mark}
            copy.generate()


def list_copies(*, photo: PostPhoto) -> list[Any]:
    """Return the copy of a photo in each format and width, made or not."""
    return [
        getattr(photo, f"picture_{key}_{width}")
        for key, _, _ in FORMATS
        for width in PostPhoto.picture.widths
    ]


def _write_jpeg(content: bytes, mark: bytes) -> bytes:
    with Image.open(BytesIO(content)) as image:
        picture = put_on_white(image)
    return write_picture(picture, "JPEG", quality=QUALITY, optimize=True, xmp=mark)

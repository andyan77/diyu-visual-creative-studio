"""图片文件的核验：认出格式、核完整性、读出实际像素。只用标准库。

PNG 逐块核校验和，并解出全部像素数据。JPEG 和 WebP 只核结构、尺寸与结尾，能发现截断，发现不了画面内部的损坏。
"""

from __future__ import annotations

import struct
import zlib

from contracts.codec import ContractError

MOST_BYTES = 50 * 1024 * 1024
MOST_PIXELS = 50_000_000
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
# Adam7 隔行扫描的七遍：起点列、起点行、列距、行距。
PASSES = ((0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4), (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2))


def inspect(data: bytes) -> dict:
    """返回 media_type、width、height。文件损坏或格式不支持时抛出 ContractError。"""
    if len(data) > MOST_BYTES:
        raise ContractError(f"图片超过 {MOST_BYTES // 1024 // 1024} MB")
    kinds = ((b"\x89PNG\r\n\x1a\n", "image/png", _png), (b"\xff\xd8\xff", "image/jpeg", _jpeg), (b"RIFF", "image/webp", _webp))
    for head, media_type, read in kinds:
        if data.startswith(head):
            try:
                width, height = read(data)
            except (struct.error, IndexError, zlib.error) as error:
                raise ContractError(f"图片损坏或不完整：{error}") from error
            if not width or not height or width * height > MOST_PIXELS:
                raise ContractError(f"图片尺寸 {width}×{height} 不可用")
            return {"media_type": media_type, "width": width, "height": height}
    raise ContractError("不是 PNG、JPEG 或 WebP 图片")


def _png(data: bytes) -> tuple[int, int]:
    at, header, pixels, palette, kind = 8, None, [], False, b""
    while kind != b"IEND":
        size, kind = struct.unpack_from(">I4s", data, at)
        body = data[at + 8:at + 8 + size]
        if len(body) != size or struct.unpack_from(">I", data, at + 8 + size)[0] != zlib.crc32(kind + body):
            raise ContractError("图片损坏或不完整：PNG 数据块校验不符")
        if (header is None) != (kind == b"IHDR"):
            raise ContractError("图片损坏：PNG 文件头缺失或重复")
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        palette |= kind == b"PLTE"
        if kind == b"IDAT":
            pixels.append(body)
        at += size + 12
    width, height, depth, color, compression, filtering, interlace = header
    if depth not in DEPTHS.get(color, ()) or compression or filtering or interlace > 1 or (color == 3 and not palette):
        raise ContractError("图片损坏：PNG 文件头不合规范")
    if width * height > MOST_PIXELS:
        return width, height

    def rows(columns: int, lines: int) -> int:
        return lines * (1 + (columns * CHANNELS[color] * depth + 7) // 8) if columns and lines else 0

    expected = rows(width, height) if not interlace else sum(
        rows((width - x + dx - 1) // dx, (height - y + dy - 1) // dy) for x, y, dx, dy in PASSES)
    unpack, found = zlib.decompressobj(), 0
    for part in pixels:
        while part and found <= expected:
            found += len(unpack.decompress(part, 1 << 20))
            part = unpack.unconsumed_tail
    if found != expected or not unpack.eof:
        raise ContractError("图片损坏或不完整：PNG 像素数据与尺寸不符")
    return width, height


def _jpeg(data: bytes) -> tuple[int, int]:
    at, size = 2, None
    while True:
        while data[at] == 0xFF and data[at + 1] == 0xFF:
            at += 1
        if data[at] != 0xFF:
            raise ContractError("图片损坏：JPEG 分段错位")
        marker, length = data[at + 1], struct.unpack_from(">H", data, at + 2)[0]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            height, width = struct.unpack_from(">HH", data, at + 5)
            size = width, height
        if marker == 0xDA:
            break
        at += 2 + length
    if not size or data.find(b"\xff\xd9", at) < 0:
        raise ContractError("图片损坏或不完整：JPEG 没有正常结尾")
    return size


def _webp(data: bytes) -> tuple[int, int]:
    size, form, chunk = struct.unpack_from("<I4s4s", data, 4)
    if form != b"WEBP" or size + 8 > len(data):
        raise ContractError("图片损坏或不完整：WebP 长度不符")
    if chunk == b"VP8X":
        return 1 + int.from_bytes(data[24:27], "little"), 1 + int.from_bytes(data[27:30], "little")
    if chunk == b"VP8L":
        bits = struct.unpack_from("<I", data, 21)[0]
        return 1 + (bits & 0x3FFF), 1 + (bits >> 14 & 0x3FFF)
    if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
        width, height = struct.unpack_from("<HH", data, 26)
        return width & 0x3FFF, height & 0x3FFF
    raise ContractError("图片损坏：WebP 内容无法识别")

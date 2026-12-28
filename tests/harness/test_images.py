"""图像通道：登记、实发、返回、读回和各种坏情形。不装 CIE，只用可控执行端。"""

import hashlib
import struct
import tempfile
import unittest
import zlib
from dataclasses import replace
from pathlib import Path
from unittest import mock

from support import Gate, HarnessCase, grant, task

from contracts.codec import ContractError, dump, parse
from contracts.execution import ExecutionTask, ReturnedImage
from harness import Harness
from harness.controlled import ControlledExecutor, draw
from harness.images import inspect

COAT, KNIT, MOOD = draw("外套正面", 40, 60), draw("毛衣正面", 50, 30), draw("参考氛围", 64, 64)


def chunk(kind, body):
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))


def png(width, height, depth, color, rows, interlace=0, extra=b""):
    head = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, color, 0, 0, interlace))
    return b"\x89PNG\r\n\x1a\n" + head + extra + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


def jpeg(width, height, tail=b"\xff\xd9"):
    frame = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8\xff\xe0\x00\x04ab" + frame + b"\xff\xda\x00\x03\x00" + b"\x12\x34" * 9 + tail


class ImageCase(HarnessCase):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.shelf = Path(folder.name)

    def file(self, name, data):
        (self.shelf / name).write_bytes(data)
        return self.shelf / name

    def studio(self, run_id="r1", project="p", admit=True, **changes):
        """登记一次带图运行和三张获准图片。"""
        given = {"uses": ["text_task", "image_task"], "limits": {"calls": 9, "images": 6}, **changes}
        harness = self.open(run_id, project=project, **given)
        if admit:
            self.images = [
                self.admit(harness, run_id, source, data, role)
                for source, data, role in (("商品:外套", COAT, "product"), ("商品:毛衣", KNIT, "product"), ("参考:氛围", MOOD, "reference"))
            ]
        return harness

    def admit(self, harness, run_id, source, data, role="product", version="1"):
        done = harness.admit_image(run_id, self.file("待登记", data), source, version)
        self.assertEqual(done["status"], "OK", done.get("reason"))
        found = done["image"]
        return {"source": source, "version": version, "role": role, "media_type": found["media_type"], "ref": found["ref"]}

    def picture_task(self, name="t1", items=1, images=1, given=None, **changes):
        given = self.images if given is None else given
        return task(name, "按这三张图各出一版", use="image_task", images=given,
                    visible=["brief", *dict.fromkeys(image["source"] for image in given)],
                    returns={"items": items, "fields": ["title"], "images": images}, cost={"images": items * images}, **changes)


class InspectTest(unittest.TestCase):
    def test_reads_what_common_files_really_contain(self):
        for data, expected in (
            (draw("a", 7, 5), ("image/png", 7, 5)),
            (png(5, 3, 8, 6, (b"\0" + b"\1" * 20) * 3), ("image/png", 5, 3)),
            (png(9, 2, 1, 3, (b"\0" + b"\1" * 2) * 2, extra=chunk(b"PLTE", b"\0" * 6)), ("image/png", 9, 2)),
            (png(3, 3, 8, 0, b"\0\1" * 2 + b"\0\1\1" + b"\0\1" * 2 + b"\0\1\1\1", interlace=1), ("image/png", 3, 3)),
            (jpeg(120, 80), ("image/jpeg", 120, 80)),
            (b"RIFF" + struct.pack("<I", 22) + b"WEBPVP8X" + struct.pack("<I", 10) + b"\0" * 4 + b"\x63\0\0\x31\0\0", ("image/webp", 100, 50)),
        ):
            with self.subTest(expected):
                self.assertEqual(tuple(inspect(data).values()), expected)

    def test_broken_files_are_told_apart_from_sound_ones(self):
        sound, flipped = draw("a", 40, 40), bytearray(draw("a", 40, 40))
        flipped[60] ^= 1
        for name, data in {
            "截断": sound[:-20], "改过一个字节": bytes(flipped), "像素不够": png(40, 40, 8, 2, b"\0" * 100),
            "像素多出": png(1, 1, 8, 0, b"\0" * 9), "没有调色板": png(1, 1, 8, 3, b"\0\0"), "尺寸为零": png(0, 4, 8, 0, b"\0"),
            "JPEG 截断": jpeg(120, 80, b""), "WebP 截断": b"RIFF\xff\0\0\0WEBPVP8X", "不是图片": b"<html>", "空文件": b"",
        }.items():
            with self.subTest(name), self.assertRaises(ContractError):
                inspect(data)


class DeliverTest(ImageCase):
    def test_source_prefix_of_drawn_previews_is_reserved(self):
        """来源以 preview: 开头的都是本系统出的预览图。外来素材用了这个名字会被当成可展示的，所以拒绝登记。"""
        harness = self.open(uses=["image_task"], limits={"calls": 1, "images": 1})
        path = self.home / "coat.png"
        path.write_bytes(draw("外套", 40, 60))
        self.assertEqual(harness.admit_image("r1", path, "preview:样衣", "1")["status"], "INVALID_INPUT")
        self.assertEqual((harness.recorded("r1", "image"), harness.admit_image("r1", path, "样衣 preview:", "1")["status"]), ({}, "OK"))

    def test_images_go_out_in_order_and_come_back_readable_after_restart(self):
        harness = self.studio()
        done = harness.submit(self.picture_task(items=2))
        request = done["request"]
        self.assertEqual((request["state"], request["visibility"], done["position"]["complete"]), ("received", "confirmed", True))
        (entry,) = self.executor.ledger().values()
        self.assertEqual(entry["images"], [[hashlib.sha256(data).hexdigest() for data in (COAT, KNIT, MOOD)]])
        self.assertEqual([len(item["images"]) for item in done["position"]["items"]], [1, 1])
        self.assertEqual((done["balance"], request["settled"]), ({"calls": 8, "images": 4}, {"calls": 1, "images": 2}))

        again = self.attach()
        self.assertEqual(again.submit(self.picture_task(items=2))["request"]["request_id"], request["request_id"])
        self.assertEqual(self.received(), 1)
        for item in again.query("r1")["positions"][0]["items"]:
            for ref in item["images"]:
                found = again.open_image("r1", ref)
                self.assertEqual((hashlib.sha256(found["data"]).hexdigest(), found["image"]["width"], found["image"]["height"]), (ref, 96, 128))
        self.assertEqual(again.open_image("r1", self.images[0]["ref"])["data"], COAT)

    def test_approved_pictures_outside_the_repository_can_be_replayed(self):
        paths = (str(self.file("甲.jpg", jpeg(300, 200))), str(self.file("乙.png", MOOD)))
        harness = self.studio()
        harness.executor.pictures = {"各出一版": paths}
        done = harness.submit(self.picture_task(items=2))
        found = [harness.open_image("r1", item["images"][0])["image"] for item in done["position"]["items"]]
        self.assertEqual([(image["media_type"], image["width"]) for image in found], [("image/jpeg", 300), ("image/png", 64)])

    def test_missing_or_reordered_input_voids_the_answer(self):
        """漏图、错序：文字送达无误也算送达不符，原返保留但不采用。"""
        for fault in ("drop_image", "swap_images"):
            with self.subTest(fault):
                harness = self.studio(fault, project=fault, id=fault, faults={"各出一版": fault})
                first = harness.submit(self.picture_task(run_id=fault, grant_id=fault, project=fault))
                self.assertEqual((first["request"]["visibility"], first["position"]["items"]), ("mismatch", []))
                self.assertIsNotNone(first["request"]["raw"])
                self.assertIn("packaging_error", first["position"]["next"])
                again = {"predecessor": first["request"]["request_id"], "reason": "packaging_error"}
                done = harness.submit(self.picture_task(run_id=fault, grant_id=fault, project=fault), again)
                self.assertTrue(done["position"]["complete"])

    def test_unverified_images_leave_visibility_unknown(self):
        harness, send = self.studio(), None
        send = harness.executor.send

        def silent(*given):
            receipt = send(*given)
            return type(receipt)(**{**{f: getattr(receipt, f) for f in receipt.__dataclass_fields__}, "received_images": None})

        with mock.patch.object(harness.executor, "send", silent):
            self.assertEqual(harness.submit(self.picture_task())["request"]["visibility"], "unknown")

    def test_broken_or_missing_picture_only_costs_its_own_item(self):
        """坏图、缺图：只有那一项不完整，好的保留，坏图原件和原因可查，补缺只补一项。"""
        for fault, reason in (("bad_image", "损坏或不完整"), ("no_image", "没有归属明确的返回图")):
            with self.subTest(fault):
                harness = self.studio(fault, project=fault, id=fault, faults={"各出一版": fault})
                mine = {"run_id": fault, "grant_id": fault, "project": fault}
                first = harness.submit(self.picture_task(items=2, **mine))
                self.assertEqual((first["request"]["state"], len(first["position"]["items"])), ("partial", 1))
                (short,) = first["request"]["result"]["incomplete"]
                self.assertIn(reason, short["reason"])
                if fault == "bad_image":
                    bad = first["request"]["result"]["images"][-1]
                    self.assertIn("reason", bad)
                    with self.assertRaises(ContractError):
                        inspect(harness.open_image(fault, bad["ref"])["data"])
                again = {"predecessor": first["request"]["request_id"], "reason": "fill_gap"}
                done = harness.submit(self.picture_task(items=1, **mine), again)
                self.assertEqual((done["position"]["complete"], len(done["position"]["items"])), (True, 2))
                self.assertEqual(done["position"]["items"][0], first["position"]["items"][0])

    def test_only_the_missing_view_is_redone_and_goes_back_to_its_place(self):
        """三个视图分成三项，只缺中间一张：另两张不重出，补回的放回第二位，每项仍是自己那张图。"""
        views = {name: self.file(f"{name}.png", draw(name)) for name in ("正面", "背面", "细节")}
        harness = self.studio()
        harness.executor.replies = {"只补背面": ({"title": "背面"},), "各出一版": tuple({"title": name} for name in views)}
        harness.executor.pictures = {"只补背面": (str(views["背面"]),), "各出一版": tuple(map(str, views.values()))}
        answer = harness.executor._answer

        def without_middle(*given):
            receipt = answer(*given)
            return replace(receipt, images=tuple(image for image in receipt.images if image.item != 1))

        with mock.patch.object(harness.executor, "_answer", without_middle):
            first = harness.submit(self.picture_task(items=3))
        self.assertEqual([item["item"]["title"] for item in first["position"]["items"]], ["正面", "细节"])
        self.assertEqual([(short["index"], short["reason"]) for short in first["request"]["result"]["incomplete"]], [(1, "应带 1 张图，没有归属明确的返回图")])

        gap = {**self.picture_task(), "segments": [{"source": "brief", "text": "只补背面"}], "must_carry": ["只补背面"]}
        done = harness.submit(gap, {"predecessor": first["request"]["request_id"], "reason": "fill_gap"})
        self.assertTrue(done["position"]["complete"])
        shown = [(item["item"]["title"], harness.open_image("r1", item["images"][0])["data"]) for item in done["position"]["items"]]
        self.assertEqual(shown, [(name, path.read_bytes()) for name, path in views.items()])
        self.assertEqual((self.received(), done["request"]["settled"]), (2, {"calls": 1, "images": 1}))

    def test_two_pictures_for_one_item_are_never_chosen_between(self):
        """执行端给一项带回两张：不猜用哪张，只有这一项不完整，两张都留作证据并计入消耗。"""
        harness = self.studio()
        answer, extra = harness.executor._answer, self.file("多出.png", MOOD)

        def doubled(*given):
            receipt = answer(*given)
            return replace(receipt, images=(*receipt.images, ReturnedImage(str(extra), 0)))

        with mock.patch.object(harness.executor, "_answer", doubled):
            done = harness.submit(self.picture_task(items=2))
        (short,) = done["request"]["result"]["incomplete"]
        self.assertEqual((short["index"], short["reason"]), (0, "应带 1 张图，返回了 2 张"))
        self.assertEqual(([item["index"] for item in done["position"]["items"]], done["balance"]), ([1], {"calls": 8, "images": 3}))
        self.assertEqual(len(done["request"]["result"]["images"]), 3)

    def test_unexpected_pictures_are_kept_and_counted(self):
        """R4：没有约定出图却返回了图：保存原件、计入消耗，不算进结果，也不因此放宽权限。"""
        harness = self.studio()
        send, extra = harness.executor.send, self.file("多出.png", MOOD)
        with mock.patch.object(harness.executor, "send", lambda *given: type(r := send(*given))(
                "completed", r.raw, None, r.metered, r.received_digest, images=({"path": str(extra)},))):
            done = harness.submit(task())
        self.assertEqual((done["request"]["state"], done["balance"]), ("received", {"calls": 8, "images": 5}))
        self.assertNotIn("images", done["position"]["items"][0])
        self.assertEqual(harness.open_image("r1", done["request"]["result"]["images"][0]["ref"])["data"], MOOD)

    def test_pictures_finished_before_a_stop_are_evidence_only(self):
        harness = self.studio(faults={"各出一版": "blind"})
        first = harness.submit(self.picture_task(items=2))["request"]["request_id"]
        stopped = {"outcome": "stopped", "images": [{"path": str(self.file("先出好.png", MOOD)), "item": 0}]}
        with mock.patch.object(harness.executor, "lookup", return_value=stopped):
            place = harness.resume("r1")["positions"][0]
        self.assertEqual((place["state"], place["items"], place["running"]), ("failed", [], []))
        kept = harness.query("r1", first)
        self.assertEqual(harness.open_image("r1", kept["request"]["result"]["images"][0]["ref"])["data"], MOOD)
        self.assertEqual(kept["balance"], {"calls": 8, "images": 4})


class RefuseTest(ImageCase):
    def refused(self, harness, given, status, reason):
        done = harness.submit(given)
        self.assertEqual(done["status"], status, done)
        self.assertIn(reason, done["reason"])
        self.assertEqual(self.received(), 0)

    def test_wrong_version_or_file_never_leaves(self):
        harness = self.studio()
        coat, knit, mood = self.images
        for changed in ({**coat, "ref": knit["ref"]}, {**coat, "media_type": "image/jpeg"}):
            self.refused(harness, self.picture_task(given=[changed, knit]), "INVALID_INPUT", "与登记的文件不符")
        self.refused(harness, self.picture_task(given=[{**coat, "version": "2"}]), "DENIED", "没有在本项目登记")
        self.refused(harness, {**self.picture_task(), "visible": ["brief"]}, "INVALID_INPUT", "可见范围以外")
        self.refused(harness, {**self.picture_task(given=[coat]), "visible": ["brief", coat["source"], mood["source"]]}, "INVALID_INPUT", "没有进入待发内容")

    def test_damaged_original_is_noticed_before_sending(self):
        harness = self.studio()
        for damage in (lambda path: path.write_bytes(COAT[:-1]), lambda path: path.unlink()):
            damage(harness.store.originals / self.images[0]["ref"])
            self.refused(harness, self.picture_task(), "INVALID_INPUT", "原件无法读回")
        self.assertEqual(harness.open_image("r1", self.images[0]["ref"])["status"], "INVALID_INPUT")

    def test_another_project_can_neither_send_nor_read(self):
        """别的项目登记过的图，知道校验值也不能引用或读取，回答不透露它存在。"""
        self.studio()
        other = self.studio("r2", "q", admit=False, id="g2")
        mine = {"run_id": "r2", "grant_id": "g2", "project": "q"}
        self.refused(other, self.picture_task(**mine), "DENIED", "没有在本项目登记")
        self.assertEqual(other.open_image("r2", self.images[0]["ref"])["status"], "NOT_FOUND")
        self.assertEqual(other.open_image("r1", self.images[0]["ref"])["status"], "NOT_FOUND")
        self.assertEqual(other.admit_image("r1", self.file("x", COAT), "商品:外套", "1")["status"], "NOT_FOUND")

    def test_a_version_names_one_file_across_the_project(self):
        self.studio()
        later = self.studio("r2", admit=False)
        self.assertEqual(later.admit_image("r2", self.file("x", KNIT), "商品:外套", "1")["status"], "CONFLICT")
        self.assertEqual(self.admit(later, "r2", "商品:外套", COAT), self.images[0])
        self.assertNotEqual(self.admit(later, "r2", "商品:外套", KNIT, version="2")["ref"], self.images[0]["ref"])
        for path, reason in ((self.shelf / "没有", "读不到"), (self.file("y", b"text"), "不是 PNG")):
            refused = later.admit_image("r2", path, "商品:裤子", "1")
            self.assertEqual(refused["status"], "INVALID_INPUT")
            self.assertIn(reason, refused["reason"])

    def test_no_silent_downgrade_to_text(self):
        """执行端不会看图、用途不出图、张数或尺寸超限、额度不够：逐一拒绝，不改按文字执行。"""
        harness = self.studio()
        self.refused(harness, {**self.picture_task(), "use": "text_task"}, "INVALID_INPUT", "不出图")
        self.refused(harness, {**self.picture_task(items=2), "cost": {"images": 1}}, "INVALID_INPUT", "不能少于")
        self.refused(harness, self.picture_task(images=2), "UNSUPPORTED", "每项最多返回一张图")
        self.refused(harness, self.picture_task(items=7), "LIMIT", "images 需要 7")
        self.refused(harness, self.picture_task(given=self.images * 3), "UNSUPPORTED", "最多收 6 张")
        wide = self.admit(harness, "r1", "商品:横幅", draw("宽", 6001, 2))
        self.refused(harness, self.picture_task(given=[wide]), "UNSUPPORTED", "请缩小后登记为新版本")
        blind = self.attach(executor=Gate())
        self.assertEqual(blind.submit(self.picture_task())["status"], "UNSUPPORTED")
        self.assertEqual(blind.executor.sent, [])
        plain = self.open("r2", id="g2", limits={"calls": 1, "images": 9})
        self.admit(plain, "r2", "商品:外套", COAT)
        self.refused(plain, self.picture_task(run_id="r2", grant_id="g2"), "DENIED", "不含用途 image_task")

    def test_a_lost_original_gives_the_slot_back(self):
        """并发为 1，确认未受理之后原件丢了：resume 零新发，让出占用，写明缺哪张。别的任务照做，放回原件后沿用原身份再发。"""
        harness = self.studio(concurrency=1)
        self.executor.faults = {"按这三张图各出一版": "reject"}
        first = harness.submit(self.picture_task())["request"]
        self.assertEqual((first["state"], first["attempts"]), ("not_accepted", 1))
        before, lost = harness.query("r1")["balance"], harness.store.originals / self.images[1]["ref"]
        kept = lost.read_bytes()
        lost.unlink()
        for _ in range(2):
            done = harness.resume("r1")
            self.assertEqual([item["status"] for item in done["refused"]], ["INVALID_INPUT"])
            for told in (done["refused"][0]["reason"], harness.query("r1", first["request_id"])["request"]["note"]):
                self.assertIn("商品:毛衣", told)
                self.assertIn("放回", told)
            place, = done["positions"]
            self.assertEqual((place["state"], place["running"], done["balance"]), ("not_accepted", [], before))
        self.assertEqual(self.received(), 0)
        self.assertEqual(harness.submit(task("t2"))["request"]["state"], "received")
        lost.write_bytes(kept)
        done = harness.resume("r1")
        found = next(item for item in done["positions"] if item["position"] == "t1/s1")
        self.assertEqual((done["refused"], found["state"], [row["request_id"] for row in found["requests"]]), ([], "received", [first["request_id"]]))
        self.assertEqual(done["balance"]["images"], before["images"] - 1)

    def test_an_original_lost_right_before_sending_gives_the_slot_back(self):
        """登记之后、发出之前才丢的，也不占着。"""
        harness, bound = self.studio(concurrency=1), Harness._bind_images

        def lose(this, task_):
            bound(this, task_)
            (harness.store.originals / self.images[0]["ref"]).unlink()
        with mock.patch.object(Harness, "_bind_images", lose):
            refused = harness.submit(self.picture_task())
        self.assertEqual(refused["status"], "INVALID_INPUT")
        place, = harness.query("r1")["positions"]
        self.assertEqual((place["state"], place["requests"][0]["taken"], place["requests"][0]["settled"]), ("not_accepted", False, {"calls": 0}))
        self.assertEqual(harness.submit(task("t2"))["request"]["state"], "received")

    def test_text_tasks_keep_their_old_identity(self):
        """没有图的任务，保存形式与加图像通道之前相同，旧运行照常重放。"""
        saved = dump(parse(ExecutionTask, task()))
        self.assertNotIn("images", saved)
        self.assertEqual(set(saved["returns"]), {"items", "fields"})
        harness = self.open()
        self.assertEqual(set(harness.submit(task())["request"]["result"]), {"complete", "incomplete", "surplus", "missing"})
        self.assertEqual(self.open("r9", id="g9").open_image("r9", "x")["status"], "NOT_FOUND")


if __name__ == "__main__":
    unittest.main()

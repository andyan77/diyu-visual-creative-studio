"""四个维度分开判的验收，对着用户 2026-12-29 列的十一个场景逐条走。全部用隔离样例，不碰真实证据，不调用模型。

判法只在 facets.js 写了一份，所以要用 node 跑它；没有 node 就跳过，并说明没有验过。
每一条都拿本机的数据和私有页的数据各算一遍，两边必须一样。
"""

import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import board  # noqa: E402
import share  # noqa: E402
import test_board  # noqa: E402
import test_share  # noqa: E402

NODE = shutil.which("node")
RUN = """const fs=require('fs'),D=JSON.parse(fs.readFileSync(0,'utf8'));
const {facets,Facets,FACETS}=new Function(fs.readFileSync(D.code,'utf8')+';return {facets,Facets,FACETS}')();
const plain=(find,at)=>Object.fromEntries(D.items.map(i=>[i.id,Object.fromEntries(Object.entries(facets(i,find(i.id,at),D.later)).map(([k,v])=>[k,[v.s,v.why,v.next]]))]));
const local=(id,at)=>D.local[at][id],told=(id,at)=>({...D.told[at][id],...(at===D.told.length-1?D.last[id]:{})}),n=D.local.length-1;
const F=Facets({indicators:D.items,state:id=>local(id,n),chip:s=>s,esc:s=>s,wrap:h=>h,link:(h,t)=>t},D.later);
console.log(JSON.stringify({local:D.local.map((_,at)=>plain(local,at)),told:D.told.map((_,at)=>plain(told,at)),top:F.top(),
  nodes:Object.fromEntries([...new Set(D.items.map(i=>i.node))].map(x=>[x,Object.fromEntries(FACETS.map(([k])=>[k,F.cell(D.items.filter(i=>i.node===x),k)]))]))}));"""


@unittest.skipUnless(NODE, "没有 node，四个维度的判法没有验过")
class FacetTest(test_share.SummaryTest):
    for _name in [name for name in dir(test_share.SummaryTest) if name.startswith("test_")]:
        locals()[_name] = None
    del _name

    def setUp(self):
        super().setUp()
        self.reached, self.later = {"src/a.py", "src/b.py"}, {}

    def look(self) -> dict:
        """现在这一版每项指标的五个状态。顺带核两份网页的数据算出来一样。"""
        self.produced()
        told = test_share.shown(self.out)["now"]
        self.assertLessEqual(share.paths(told), share.FIELDS, "四个维度没有多带出字段")
        items = [{**item, "code": None} for item in self.now["plan"]["indicator"]]
        done = subprocess.run([NODE, "-e", RUN], input=json.dumps({
            "code": str(HERE / "facets.js"), "items": items, "later": self.later, "local": [view["found"] for view in self.now["views"]], "told": [view["found"] for view in told["views"]], "last": told["found"]}),
            capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        self.got = json.loads(done.stdout)
        # 最终验收的理由在私有页上把审查标题换成了编号，只比状态。
        same = lambda views: {key: {name: value if name != "final" else value[0] for name, value in item.items()} for key, item in views[-1].items()}
        self.assertEqual(same(self.got["local"]), same(self.got["told"]), "本机和私有页说的一样")
        return {key: {name: value[0] for name, value in item.items()} for key, item in self.got["local"][-1].items()}

    def why(self, key: str, name: str) -> str:
        return self.got["local"][-1][key][name][1]

    def test_01_built_and_tested_but_not_reviewed(self):
        self.checked()
        self.assertEqual(self.look()["a"], {"build": "pass", "test": "pass", "review": "none", "worth": "na", "final": "part"})

    def test_02_a_blocking_review_names_what_it_hit(self):
        """审查没有通过，只点了甲的名：甲的审查变红，乙写待核，两项的工程和测试都不受牵连。"""
        self.checked()
        self.recorded("独立审查", self.git("rev-parse", "HEAD"), result="fail", hits=["a"])
        found = self.look()
        self.assertEqual((found["a"]["review"], found["b"]["review"]), ("fail", "none"))
        self.assertIn("待核", self.why("b", "review"))
        self.assertEqual((found["a"]["build"], found["a"]["test"], found["b"]["test"]), ("pass", "pass", "pass"))
        self.assertEqual(self.got["top"]["stop"], 1)

    def test_03_fixed_and_waiting_is_not_passed(self):
        """改了还没有测过：仍算没有修好。测过了：写已经修复、等复核，不提前变绿。送出复核后是进行中。"""
        self.test_02_a_blocking_review_names_what_it_hit()
        self.put("src/a.py", "a = 2\n")
        fixed = self.commit("fixed")
        self.assertEqual(self.look()["a"]["review"], "fail")
        self.checked()
        found = self.look()["a"]
        self.assertEqual((found["test"], found["review"], found["final"]), ("pass", "part", "part"))
        self.assertIn("等复核", self.why("a", "review"))
        self.assertEqual((self.got["top"]["redo"], self.got["top"]["stop"]), (1, 0), "没有点名的不混进等复核")
        self.recorded("独立审查", fixed, result="open")
        self.assertEqual((self.look()["a"]["review"], self.got["top"]["going"]), ("work", 4), "同一版里有代码的四项都在审")

    def test_04_a_passed_review_turns_it_green_by_itself(self):
        self.test_03_fixed_and_waiting_is_not_passed()
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        found = self.look()
        self.assertEqual((found["a"]["review"], found["a"]["final"], found["b"]["final"]), ("pass", "pass", "pass"))

    def test_05_and_09_engineering_does_not_wait_for_effect_put_off(self):
        """工程都过了，创意好不好还没有证据，而且已定后置：环节的最终验收通过，专业效力照样写待验证。没有后置的，环节就要等。"""
        items = test_board.PLAN["indicator"]
        before = items[2]["node"]
        items[2]["node"] = "01"
        self.addCleanup(items[2].__setitem__, "node", before)
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.checked()
        self.look()
        self.assertNotEqual(self.got["nodes"]["01"]["final"]["s"], "pass", "没有说后置，照现行标准要等")
        self.later = {"worth": "已定后置"}
        found = self.look()
        self.assertEqual((found["worth"]["worth"], found["worth"]["final"]), ("none", "none"), "后置的那一项自己不变绿")
        self.assertEqual((self.got["nodes"]["01"]["final"]["s"], self.got["nodes"]["01"]["worth"]["s"]), ("pass", "none"))
        self.assertEqual(found["worth"]["test"], "pass", "用例过了只算测试，不算效果")

    def test_06_one_change_leaves_the_rest_alone(self):
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.checked()
        self.put("src/a.py", "a = 3\n")
        self.commit("only a")
        found = self.look()
        self.assertEqual((found["a"]["test"], found["a"]["review"]), ("none", "none"))
        self.assertIn("之后代码改了", self.why("a", "review"))
        self.assertEqual(found["b"], {"build": "pass", "test": "pass", "review": "pass", "worth": "na", "final": "pass"})

    def test_07_what_passed_and_broke_again_turns_red(self):
        self.recorded("独立审查", self.git("rev-parse", "HEAD"))
        self.checked()
        self.assertEqual(self.look()["a"]["test"], "pass")
        self.checked(a="fail")
        found = self.look()["a"]
        self.assertEqual((found["test"], found["build"], found["final"]), ("fail", "part", "fail"))
        self.assertIn("预期 1，实际 2", self.now["views"][-1]["found"]["a"]["proof"][-1]["detail"])
        self.assertEqual([entry["state"] for entry in self.now["trail"]["a"]], ["pass", "fail"], "历史照留")

    def test_08_stale_evidence_is_not_a_failure(self):
        """用例和独立评价都是旧版本上的：写证据失效，不写功能坏了，也不留着绿灯。"""
        self.checked()
        self.recorded("独立评价", self.git("rev-parse", "HEAD"), ["worth"])
        self.assertEqual(self.look()["worth"]["worth"], "pass")
        self.put("src/a.py", "a = 4\n")
        self.commit("later")
        found = self.look()
        self.assertEqual((found["a"]["test"], found["worth"]["worth"]), ("none", "none"))
        for key, name in (("a", "test"), ("worth", "worth")):
            self.assertIn("证据失效", self.why(key, name))
        self.assertEqual((self.got["top"]["stop"], self.got["top"]["worn"] >= 2), (0, True))

    def test_10_the_two_versions_are_told_apart(self):
        """本机换了版本、线上还没有回读：本机页分开写两个快照，并说线上还不是这一版。"""
        self.checked()
        self.produced(self.consent)
        outlet, first = share.Outlet(self.out, self.repo), test_share.shown(self.out)["now"]
        outlet.sent(first, "https://claude.ai/artifact/x")
        self.assertEqual(outlet.confirm((self.out / "待发.html").read_text(encoding="utf-8")), "confirmed")
        self.checked(a="fail")
        told = self.produced(self.consent)
        self.assertNotEqual(told["snapshot"], told["done"]["id"])
        self.assertEqual(told["done"]["id"], first["snapshot"])
        self.assertIn("线上还不是这一版", (HERE / "page.html").read_text(encoding="utf-8"))

    def test_11_an_older_version_shows_what_held_then(self):
        """先好后坏：看旧版本是当时的绿，看现在是红。私有页没有带旧版本的明细，就说没有带，不猜。"""
        self.checked()
        self.checked(a="fail")
        self.look()
        self.assertEqual([view["a"]["test"][0] for view in self.got["local"]], ["pass", "fail", "fail"])
        self.assertEqual(self.got["told"][0]["a"]["test"][0], "none")
        self.assertIn("请看本机工作台", self.got["told"][0]["a"]["test"][1])
        self.assertEqual([view["a"]["final"][0] for view in self.got["told"]], ["part", "fail", "fail"])

    def test_named_once_and_not_again_is_neither_waiting_nor_passed(self):
        """甲点过名，改好以后又审了一次，这次只点了乙：甲写复核没有再点它，不说还没有复核，也不变绿；乙是红的。甲以后再改，又要等复核。"""
        self.test_02_a_blocking_review_names_what_it_hit()
        self.put("src/a.py", "a = 2\n")
        self.commit("fixed")
        self.checked()
        self.recorded("独立审查", self.git("rev-parse", "HEAD"), result="fail", hits=["b"])
        found = self.look()
        self.assertEqual((found["a"]["review"], found["b"]["review"], found["a"]["final"], self.got["top"]["redo"]), ("part", "fail", "part", 0))
        self.assertIn("没有再点它", self.why("a", "review"))
        self.put("src/a.py", "a = 3\n")
        self.commit("again")
        self.checked()
        self.assertEqual((self.look()["a"]["review"], self.got["top"]["redo"]), ("part", 1))

    def test_an_old_extra_note_does_not_undo_a_repair(self):
        """修好并测过了，只是另有一条旧版本上的补充证据失效：审查写等复核，不写没有修好；测试照实写部分。"""
        self.recorded("可控", self.git("rev-parse", "HEAD"), ["a"])
        self.test_02_a_blocking_review_names_what_it_hit()
        self.put("src/a.py", "a = 2\n")
        self.commit("fixed")
        self.checked()
        found = self.look()["a"]
        self.assertEqual((found["test"], found["review"]), ("part", "part"))

    def test_nothing_yet_is_said_plainly(self):
        """现在这一版还没有依据的，写还没有证据，不说成明细没有带。"""
        self.look()
        self.assertEqual(self.why("worth", "worth"), "还没有证据")

    def test_code_nobody_reaches_is_not_built(self):
        """只有孤立的代码：用例过了，工程实现也不算完成。还没有写出来的是未建设。"""
        self.reached = {"src/b.py"}
        self.checked()
        found = self.look()
        self.assertEqual((found["a"]["build"], found["a"]["test"], found["b"]["build"], found["never"]["build"]), ("part", "pass", "pass", "void"))
        self.assertEqual(found["a"]["final"], "part", "接没接上只写进工程实现，最终验收的规则没有变")

    def test_the_way_in_is_followed_through_local_imports(self):
        for name, text in {"src/studio/__init__.py": "", "src/studio/__main__.py": "from . import app\n", "src/studio/app.py": "def go():\n    from kit.deep import thing\n", "src/kit/__init__.py": "", "src/kit/deep.py": "thing = 1\n", "src/kit/alone.py": ""}.items():
            self.put(name, text)
        self.assertEqual(board.reach(self.repo), {"src/studio/__init__.py", "src/studio/__main__.py", "src/studio/app.py", "src/kit/__init__.py", "src/kit/deep.py"})


if __name__ == "__main__":
    os.chdir(HERE.parents[1])
    unittest.main()

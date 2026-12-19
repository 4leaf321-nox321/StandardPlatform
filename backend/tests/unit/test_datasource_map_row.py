"""받은 행 하나를 파일의 행으로 바꾸며 **바깥 식별자를 가른다**(2026-12-19 점검 D5 · D6).

외부 식별자는 비교키(`compare_key` — NFKC · 대소문자 접기) 그대로 별칭 칸(200자)에 남고, 같은
소스 안에서 비교키가 같으면 같은 항목이다. 그래서 길이도 겹침도 비교키로 센다.
"""

from __future__ import annotations

from app.modules.datasources import services

MAPPING = services.Mapping(
    external_key="id", columns=[services.Column(source="name", target="label")]
)


def test_바깥_식별자의_길이는_비교키로_센다() -> None:
    exact = services.map_row(MAPPING, {"id": "가" * 200, "name": "A"}, "src")
    assert exact.error is None and exact.external_id == "가" * 200
    # 「ß」 는 비교키에서 「ss」 — 101자가 202자로 저장될 뻔했다(그 조각이 DB 에서 거절됐다).
    long = services.map_row(MAPPING, {"id": "ß" * 101, "name": "B"}, "src")
    assert long.error is not None and "200자를 넘습니다(202자)" in long.error, long.error
    assert long.external_id == "ß" * 40 + "…"  # 기록에 실을 앞부분


def test_받은_행끼리_같은_바깥_식별자는_뒤의_것이_오류다() -> None:
    mapped = [
        services.map_row(MAPPING, {"id": one, "name": "A"}, "src")
        for one in ("V-7", "V-1", "\uff56-7", "")  # 전각 · 소문자도 같은 항목이다
    ]
    services._mark_repeats(mapped)
    assert [one.error is None for one in mapped] == [True, True, False, False]
    assert str(mapped[2].error).startswith("같은 바깥 식별자가 1행에도")
    assert "비어 있습니다" in str(mapped[3].error)  # 다른 까닭의 오류는 그대로


def test_대소문자_전각만_다른_바깥_식별자가_겹치면_그_둘을_말한다() -> None:
    """원천이 대소문자로 구별하는 식별자(「P-100」 · 「p-100」)일 수 있다 — 「같은 항목을 두 번
    보냈습니다」 라고만 하면 원천 담당자는 있지도 않은 중복을 찾는다."""
    mapped = [
        services.map_row(MAPPING, {"id": one, "name": "A"}, "src")
        for one in ("P-100", "p-100", "P-100")
    ]
    services._mark_repeats(mapped)
    alike, same = str(mapped[1].error), str(mapped[2].error)
    assert alike.startswith("같은 바깥 식별자가 1행에도"), alike
    assert "「P-100」 과 「p-100」" in alike and "대소문자 · 전각만 달라" in alike, alike
    assert "두 번 보냈습니다" in same and "대소문자" not in same, same


def test_NUL_이_든_바깥_식별자는_오류_행이다() -> None:
    """NUL 은 DB 가 글자로 받지 않는다 — 그 행을 찾는 질의 · 외부 식별자 저장이 통째로
    거절돼, 기록에는 어느 행인지 없이 「동기화가 도중에 멈췄습니다」 만 남았다(200자를 넘는
    것과 같다)."""
    mapped = services.map_row(MAPPING, {"id": "V-\x007", "name": "A"}, "src")
    assert mapped.error is not None and "NUL" in mapped.error, mapped.error
    assert mapped.external_id == "V-7"  # 기록에 실을 모양(NUL 은 빼고)
    # 200자도 넘으면 NUL 을 먼저 말한다 — 길이의 말은 앞 40자를 식별자 자리에 실어, 그 안의
    # NUL 이 실행 기록(JSONB)에서 거절됐다.
    long = services.map_row(MAPPING, {"id": "V-\x00" + "가" * 250, "name": "A"}, "src")
    assert long.error is not None and "NUL" in long.error, long.error
    assert "\x00" not in long.external_id, long.external_id


def test_NUL_이_든_값은_그_열을_말하는_오류_행이다() -> None:
    """다시 찾기는 받은 이름을 DB 에 묻고, 실행 기록(JSONB)도 NUL 을 못 담는다 — 그 값 하나에
    동기화가 어느 행인지 없이 「도중에 멈췄습니다」 로 끝났다. 말에는 그 값을 싣지 않는다."""
    mapping = services.Mapping(
        external_key="id",
        columns=[
            services.Column(source="name", target="label"),
            services.Column(source="other", target="alias"),
        ],
    )
    named = services.map_row(mapping, {"id": "V-1", "name": "Al\x00pha"}, "src")
    listed = services.map_row(
        mapping, {"id": "V-2", "name": "B", "other": ["x", "y\x00"]}, "src"
    )
    for one, column in ((named, "name"), (listed, "other")):
        assert one.error is not None and one.error.startswith(f"{column}: "), one.error
        assert "NUL" in one.error and "\x00" not in one.error, one.error

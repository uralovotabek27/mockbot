import os
import re
import json
import math
import logging
import asyncio
import io
import zipfile
import pandas as pd
from aiohttp import web
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import WebAppInfo, ReplyKeyboardMarkup, KeyboardButton, MenuButtonWebApp
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from dotenv import load_dotenv
from models import SessionLocal, Test, Question, Result

print("\n" + "=" * 30)
print("DEBUG: Dastur yuklanmoqda...")

load_dotenv()
API_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")
BASE_URL = (os.getenv("RENDER_EXTERNAL_URL") or os.getenv("WEBHOOK_BASE", "")).rstrip("/")
WEBHOOK_PATH = "/webhook"
PORT = int(os.getenv("PORT", 8000))
MAX_SCALE = 75
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

logging.basicConfig(level=logging.INFO)
bot = Bot(token=API_TOKEN)
dp = Dispatcher()


def norm_ans(val):
    if val is None:
        return ""
    return str(val).strip().lower().replace(",", ".")


def _safe_filename(name: str, fallback: str = "test") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", (name or "").strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("._")
    return cleaned or fallback


def _build_test_excel_bytes(test_obj, results_rows) -> bytes:
    total_q = len(test_obj.questions) if (test_obj and test_obj.questions) else 45
    rows = []
    for idx, r in enumerate(results_rows, start=1):
        pct = round((float(r.raw_score or 0) / total_q) * 100, 1) if total_q > 0 else 0.0
        rows.append({
            "T/r": idx,
            "F.I.SH": r.user_name or "Ishtirokchi",
            "Telegram": f"@{r.user_handle}" if r.user_handle else "-",
            "User ID": r.user_id,
            "Test": test_obj.name if test_obj else "Test",
            "Xom ball": r.raw_score,
            "Savollar soni": total_q,
            "Foiz (%)": pct,
            "Rash balli": r.scale_score,
            "Daraja": r.level,
            "Sana": r.created_at.strftime("%d.%m.%Y %H:%M") if r.created_at else "",
        })

    if not rows:
        rows.append({
            "T/r": "",
            "F.I.SH": "Bu test bo'yicha hali natijalar yo'q",
            "Telegram": "",
            "User ID": "",
            "Test": test_obj.name if test_obj else "Test",
            "Xom ball": "",
            "Savollar soni": total_q,
            "Foiz (%)": "",
            "Rash balli": "",
            "Daraja": "",
            "Sana": "",
        })

    df = pd.DataFrame(rows)
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Natijalar")
    output.seek(0)
    return output.read()


def compute_result(raw, total):
    if total <= 0:
        return 0.0, "NC"
    p = raw / total

    if p >= 0.99:
        scale = float(MAX_SCALE)
    elif p <= 0.01:
        scale = 0.0
    else:
        logit = math.log(p / (1 - p))
        scale = round(((logit + 4.6) / 9.2) * MAX_SCALE, 1)
        scale = max(0.0, min(float(MAX_SCALE), scale))

    percentage = p * 100
    if percentage >= 86:
        lvl = "A+"
    elif percentage >= 80:
        lvl = "A"
    elif percentage >= 70:
        lvl = "B+"
    elif percentage >= 60:
        lvl = "B"
    elif percentage >= 50:
        lvl = "C+"
    elif percentage >= 40:
        lvl = "C"
    else:
        lvl = "NC"

    return scale, lvl


def build_answer_breakdown(test_obj, user_answers):
    answers_map = user_answers if isinstance(user_answers, dict) else {}
    questions_by_num = {q.number: q for q in (test_obj.questions if test_obj else [])}
    all_nums = sorted(set(questions_by_num.keys()) | {int(k) for k in answers_map.keys() if str(k).isdigit()})

    items = []
    mistakes_count = 0

    for num in all_nums:
        q = questions_by_num.get(num)
        qtype = q.qtype if q else ("pair" if num >= 36 else "choice")
        ua = answers_map.get(str(num), answers_map.get(num))

        if qtype == "choice":
            correct_val = (q.correct_a if q else "") or ""
            user_val = ua if isinstance(ua, str) else ""
            is_ok = bool(norm_ans(user_val) and norm_ans(user_val) == norm_ans(correct_val))
            if not is_ok:
                mistakes_count += 1
            items.append({
                "number": num,
                "qtype": "choice",
                "user_answer": user_val,
                "correct_answer": correct_val,
                "is_correct": is_ok,
                "score": 1.0 if is_ok else 0.0,
                "max_score": 1.0,
            })
        else:
            correct_a = (q.correct_a if q else "") or ""
            correct_b = (q.correct_b if q else "") or ""
            ua_dict = ua if isinstance(ua, dict) else {}
            user_a = ua_dict.get("a", "") or ""
            user_b = ua_dict.get("b", "") or ""

            ok_a = bool(norm_ans(user_a) and norm_ans(user_a) == norm_ans(correct_a))
            ok_b = bool(norm_ans(user_b) and norm_ans(user_b) == norm_ans(correct_b))
            part_score = (0.5 if ok_a else 0.0) + (0.5 if ok_b else 0.0)
            is_ok = ok_a and ok_b
            if not is_ok:
                mistakes_count += 1

            items.append({
                "number": num,
                "qtype": "pair",
                "user_a": user_a,
                "user_b": user_b,
                "correct_a": correct_a,
                "correct_b": correct_b,
                "ok_a": ok_a,
                "ok_b": ok_b,
                "is_correct": is_ok,
                "score": part_score,
                "max_score": 1.0,
            })

    return items, mistakes_count


@dp.message(Command("start"))
async def cmd_start(message: types.Message):
    if not BASE_URL:
        await message.answer("Xato: .env faylida WEBHOOK_BASE (sayt manzili) ko'rsatilmagan!")
        return

    if message.from_user.id == ADMIN_ID:
        await message.answer(
            f"Salom, Admin!\nAdmin panel: {BASE_URL}/admin (yoki http://localhost:{PORT}/admin)\n"
            f"Excel eksport (barcha): {BASE_URL}/api/admin/export?password={ADMIN_PASSWORD}\n"
            f"Har bir test alohida Excel (ZIP): {BASE_URL}/api/admin/export/all-by-test.zip?password={ADMIN_PASSWORD}"
        )

    kb = [[KeyboardButton(text="Mock Testni boshlash", web_app=WebAppInfo(url=BASE_URL))]]
    await message.answer(
        "Matematika mock testiga xush kelibsiz! Testni boshlash uchun pastdagi tugmani bosing.",
        reply_markup=ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True),
    )


async def on_startup(bot: Bot):
    if BASE_URL:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(text="Testni ochish", web_app=WebAppInfo(url=BASE_URL))
        )
        print(f"DEBUG: Menyu tugmasi o'rnatildi: {BASE_URL}")


@dp.message(F.content_type == types.ContentType.WEB_APP_DATA)
async def on_web_data(message: types.Message):
    try:
        data = json.loads(message.web_app_data.data)
    except Exception:
        await message.answer("Yuborilgan ma'lumot formati noto'g'ri.")
        return

    user = message.from_user
    db = SessionLocal()
    try:
        active = db.query(Test).filter(Test.is_active == True).order_by(Test.id.desc()).first()
        if not active:
            await message.answer("Hozircha faol test mavjud emas.")
            return

        existing = (
            db.query(Result)
            .filter(Result.test_id == active.id, Result.user_id == user.id)
            .first()
        )
        if existing:
            await message.answer(
                f"Siz '{active.name}' testini allaqachon topshirgansiz!\n"
                f"Oldingi natijangiz: {existing.raw_score} ball ({existing.level})"
            )
            return

        raw = 0.0
        for q in active.questions:
            ua = data.get(str(q.number))
            if q.qtype == "choice":
                if norm_ans(ua) and norm_ans(ua) == norm_ans(q.correct_a):
                    raw += 1.0
            elif isinstance(ua, dict):
                if norm_ans(ua.get("a")) and norm_ans(ua.get("a")) == norm_ans(q.correct_a):
                    raw += 0.5
                if norm_ans(ua.get("b")) and norm_ans(ua.get("b")) == norm_ans(q.correct_b):
                    raw += 0.5

        total = len(active.questions)
        scale, lvl = compute_result(raw, total)

        res_row = Result(
            test_id=active.id,
            user_id=user.id,
            user_name=user.full_name,
            user_handle=user.username,
            answers=data,
            raw_score=raw,
            scale_score=scale,
            level=lvl,
        )
        db.add(res_row)
        db.commit()

        await message.answer(
            f"Javoblar qabul qilindi!\n\n"
            f"Test: {active.name}\n"
            f"Xom ball: {raw}/{total}\n"
            f"Shkala ball: {scale}/{MAX_SCALE}\n"
            f"Daraja: {lvl}"
        )
    finally:
        db.close()


async def api_submit(req):
    try:
        body = await req.json()
    except Exception:
        return web.json_response({"ok": False, "error": "invalid_json"}, status=400)

    test_id = body.get("test_id")
    user_id = body.get("user_id")
    answers = body.get("answers")
    if not test_id or not isinstance(answers, dict):
        return web.json_response({"ok": False, "error": "missing_data"}, status=400)

    db = SessionLocal()
    try:
        active = db.query(Test).filter(Test.id == int(test_id)).first()
        if not active:
            return web.json_response({"ok": False, "error": "test_not_found"}, status=404)

        if user_id:
            existing = (
                db.query(Result)
                .filter(Result.test_id == active.id, Result.user_id == int(user_id))
                .first()
            )
            if existing:
                return web.json_response(
                    {"ok": False, "already_done": True,
                     "message": f"Siz bu testni allaqachon topshirgansiz! Ball: {existing.raw_score}"},
                    status=409,
                )

        raw = 0.0
        for q in active.questions:
            ua = answers.get(str(q.number))
            if q.qtype == "choice":
                if norm_ans(ua) and norm_ans(ua) == norm_ans(q.correct_a):
                    raw += 1.0
            elif isinstance(ua, dict):
                if norm_ans(ua.get("a")) and norm_ans(ua.get("a")) == norm_ans(q.correct_a):
                    raw += 0.5
                if norm_ans(ua.get("b")) and norm_ans(ua.get("b")) == norm_ans(q.correct_b):
                    raw += 0.5

        total = len(active.questions)
        scale, lvl = compute_result(raw, total)

        db.add(Result(
            test_id=active.id,
            user_id=int(user_id) if user_id else 0,
            user_name=body.get("user_name") or "Ishtirokchi",
            user_handle=body.get("user_handle"),
            answers=answers,
            raw_score=raw,
            scale_score=scale,
            level=lvl,
        ))
        db.commit()

        return web.json_response({
            "ok": True,
            "raw_score": raw,
            "total": total,
            "scale_score": scale,
            "level": lvl,
        })
    finally:
        db.close()


async def api_active_tests(req):
    db = SessionLocal()
    try:
        tests = db.query(Test).filter(Test.is_active == True).order_by(Test.id.desc()).all()
        data = [
            {
                "id": t.id,
                "name": t.name,
                "time": t.time_limit,
                "count": len(t.questions),
            }
            for t in tests
        ]
        return web.json_response({"tests": data})
    finally:
        db.close()


async def api_test_details(req):
    test_id = req.match_info.get("id")
    db = SessionLocal()
    try:
        test = db.query(Test).filter(Test.id == int(test_id)).first()
        if not test:
            return web.json_response({"error": "not_found"}, status=404)

        qs = []
        for q in sorted(test.questions, key=lambda x: x.number):
            default_opts = (
                ["A", "B", "C", "D", "E", "F"]
                if (q.qtype == "choice" and 33 <= q.number <= 35)
                else (["A", "B", "C", "D"] if q.qtype == "choice" else [])
            )
            opts = getattr(q, "options", None) or default_opts
            qs.append({
                "number": q.number,
                "qtype": q.qtype,
                "text": getattr(q, "text", "") or "",
                "options": opts,
            })
        return web.json_response({"name": test.name, "time": test.time_limit, "questions": qs})
    finally:
        db.close()


async def api_user_stats(req):
    user_id = req.query.get("user_id")
    if not user_id:
        return web.json_response({"error": "no_id"}, status=400)
    db = SessionLocal()
    try:
        results = db.query(Result).filter(Result.user_id == int(user_id)).all()
        if not results:
            return web.json_response({"total": 0, "avg": 0, "best": 0, "history": []})

        avg_score = round(sum(r.scale_score for r in results) / len(results), 1)
        best_score = max(r.scale_score for r in results)
        history = [
            {
                "test": r.test.name if r.test else "Test",
                "score": r.scale_score,
                "date": r.created_at.strftime("%d.%m") if r.created_at else "",
            }
            for r in results[-5:]
        ]
        return web.json_response({
            "total": len(results),
            "avg": avg_score,
            "best": best_score,
            "history": history,
        })
    finally:
        db.close()


async def api_user_results(req):
    user_id = req.query.get("user_id")
    if not user_id:
        return web.json_response({"error": "no_id"}, status=400)
    db = SessionLocal()
    try:
        results = db.query(Result).filter(Result.user_id == int(user_id)).order_by(Result.id.desc()).all()
        data = [
            {
                "test_name": r.test.name if r.test else "Test",
                "scale": r.scale_score,
                "level": r.level,
                "date": r.created_at.strftime("%d.%m.%Y") if r.created_at else "",
            }
            for r in results
        ]
        return web.json_response(data)
    finally:
        db.close()


async def api_admin_login(req):
    try:
        body = await req.json()
    except Exception:
        return web.json_response({"ok": False, "error": "invalid_json"}, status=400)

    pw = (body.get("password") or "").strip()
    if pw != ADMIN_PASSWORD:
        return web.json_response({"ok": False, "error": "auth"}, status=403)

    return web.json_response({"ok": True, "message": "Parol tasdiqlandi"})


async def api_export_excel(req):
    if req.query.get("password") != ADMIN_PASSWORD:
        return web.json_response({"error": "auth"}, status=403)

    test_id_raw = (req.query.get("test_id") or "").strip()
    db = SessionLocal()
    try:
        if test_id_raw:
            if not test_id_raw.isdigit():
                return web.json_response({"error": "invalid_test_id"}, status=400)
            test_obj = db.query(Test).filter(Test.id == int(test_id_raw)).first()
            if not test_obj:
                return web.json_response({"error": "test_not_found"}, status=404)

            results = (
                db.query(Result)
                .filter(Result.test_id == test_obj.id)
                .order_by(Result.scale_score.desc(), Result.id.asc())
                .all()
            )
            xlsx_bytes = _build_test_excel_bytes(test_obj, results)
            filename = f"{_safe_filename(test_obj.name, f'test_{test_obj.id}')}_natijalar.xlsx"
            return web.Response(
                body=xlsx_bytes,
                content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )

        results = db.query(Result).order_by(Result.id.desc()).all()
        data = [
            {
                "F.I.SH": r.user_name,
                "Telegram": f"@{r.user_handle}" if r.user_handle else "-",
                "Test": r.test.name if r.test else "O'chirilgan",
                "Xom ball": r.raw_score,
                "Rash balli": r.scale_score,
                "Daraja": r.level,
                "Sana": r.created_at.strftime("%d.%m.%Y %H:%M") if r.created_at else "",
            }
            for r in results
        ]
        df = pd.DataFrame(data)
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="Natijalar")
        output.seek(0)
        return web.Response(
            body=output.read(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="results.xlsx"'},
        )
    finally:
        db.close()


async def api_export_all_tests_zip(req):
    if req.query.get("password") != ADMIN_PASSWORD:
        return web.json_response({"error": "auth"}, status=403)

    db = SessionLocal()
    try:
        tests = db.query(Test).order_by(Test.id.desc()).all()
        zip_buf = io.BytesIO()
        used_names = set()

        with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for t in tests:
                results = (
                    db.query(Result)
                    .filter(Result.test_id == t.id)
                    .order_by(Result.scale_score.desc(), Result.id.asc())
                    .all()
                )
                base_name = f"{_safe_filename(t.name, f'test_{t.id}')}_natijalar.xlsx"
                fname = base_name
                counter = 2
                while fname in used_names:
                    fname = f"{_safe_filename(t.name, f'test_{t.id}')}_{t.id}_{counter}_natijalar.xlsx"
                    counter += 1
                used_names.add(fname)

                xlsx_bytes = _build_test_excel_bytes(t, results)
                zf.writestr(fname, xlsx_bytes)

        zip_buf.seek(0)
        return web.Response(
            body=zip_buf.read(),
            content_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="har_bir_test_excel_natijalari.zip"'},
        )
    finally:
        db.close()


async def api_admin_save(req):
    body = await req.json()
    if body.get("password") != ADMIN_PASSWORD:
        return web.json_response({"error": "auth"}, status=403)

    db = SessionLocal()
    try:
        db.query(Test).update({Test.is_active: False})
        t = Test(
            name=(body.get("name") or "Test").strip(),
            time_limit=int(body.get("time", 60)),
            is_active=True,
        )
        db.add(t)
        db.flush()

        for q in body.get("questions", []):
            num = int(q.get("number", 0))
            qtype = q.get("qtype", "choice")
            opts = q.get("options")
            if not opts and qtype == "choice":
                opts = ["A", "B", "C", "D", "E", "F"] if 33 <= num <= 35 else ["A", "B", "C", "D"]

            q_kwargs = {
                "test_id": t.id,
                "number": num,
                "qtype": qtype,
                "correct_a": (q.get("correct_a") or "").strip(),
                "correct_b": (q.get("correct_b") or "").strip(),
            }
            if hasattr(Question, "options"):
                q_kwargs["options"] = opts or []
            if hasattr(Question, "text"):
                q_kwargs["text"] = q.get("text", "")

            db.add(Question(**q_kwargs))

        db.commit()
        return web.json_response({"ok": True, "test_id": t.id})
    finally:
        db.close()


async def api_admin_tests(req):
    if req.query.get("password") != ADMIN_PASSWORD:
        return web.json_response({"error": "auth"}, status=403)
    db = SessionLocal()
    try:
        tests = db.query(Test).order_by(Test.id.desc()).all()
        data = [
            {
                "id": t.id,
                "name": t.name,
                "time": t.time_limit,
                "is_active": bool(t.is_active),
                "count": len(t.questions),
            }
            for t in tests
        ]
        return web.json_response({"tests": data})
    finally:
        db.close()


async def api_admin_activate(req):
    body = await req.json()
    if body.get("password") != ADMIN_PASSWORD:
        return web.json_response({"error": "auth"}, status=403)
    test_id = int(req.match_info.get("id"))
    db = SessionLocal()
    try:
        target = db.query(Test).filter(Test.id == test_id).first()
        if not target:
            return web.json_response({"error": "not_found"}, status=404)
        db.query(Test).update({Test.is_active: False})
        target.is_active = True
        db.commit()
        return web.json_response({"ok": True, "active_id": target.id})
    finally:
        db.close()


async def api_admin_delete_test(req):
    if req.query.get("password") != ADMIN_PASSWORD:
        return web.json_response({"error": "auth"}, status=403)
    test_id = int(req.match_info.get("id"))
    db = SessionLocal()
    try:
        target = db.query(Test).filter(Test.id == test_id).first()
        if not target:
            return web.json_response({"error": "not_found"}, status=404)
        db.delete(target)
        db.commit()
        return web.json_response({"ok": True})
    finally:
        db.close()


async def api_admin_monitoring(req):
    if req.query.get("password") != ADMIN_PASSWORD:
        return web.json_response({"error": "auth"}, status=403)
    db = SessionLocal()
    try:
        active_test = db.query(Test).filter(Test.is_active == True).order_by(Test.id.desc()).first()
        rows = db.query(Result).order_by(Result.id.desc()).limit(50).all()
        avg_scale = round(sum(r.scale_score for r in rows) / len(rows), 1) if rows else 0.0

        recent = []
        for r in rows:
            total_q = len(r.test.questions) if (r.test and r.test.questions) else 45
            breakdown, mistakes_count = build_answer_breakdown(r.test, r.answers)
            recent.append({
                "id": r.id,
                "name": r.user_name or "Ishtirokchi",
                "handle": r.user_handle,
                "test": r.test.name if r.test else "Test",
                "raw": r.raw_score,
                "total": total_q,
                "scale": r.scale_score,
                "level": r.level,
                "mistakes_count": mistakes_count,
                "time": r.created_at.strftime("%d/%m/%Y %H:%M") if r.created_at else "",
                "details": breakdown,
            })

        return web.json_response({
            "active_test": active_test.name if active_test else "Faol test yo'q",
            "finished_count": len(rows),
            "avg_scale": avg_scale,
            "recent": recent,
        })
    finally:
        db.close()


async def api_admin_results(req):
    if req.query.get("password") != ADMIN_PASSWORD:
        return web.json_response({"error": "auth"}, status=403)
    db = SessionLocal()
    try:
        rows = db.query(Result).order_by(Result.id.desc()).all()
        data = [
            {
                "id": r.id,
                "name": r.user_name,
                "handle": r.user_handle,
                "raw": r.raw_score,
                "scale": r.scale_score,
                "level": r.level,
                "time": r.created_at.isoformat() if r.created_at else "",
            }
            for r in rows
        ]
        return web.json_response({"count": len(data), "results": data})
    finally:
        db.close()


async def route_index(req):
    return web.FileResponse(os.path.join(BASE_DIR, "static", "index.html"))


async def route_test(req):
    return web.FileResponse(os.path.join(BASE_DIR, "static", "test.html"))


async def route_admin(req):
    return web.FileResponse(os.path.join(BASE_DIR, "static", "admin.html"))


async def start_all():
    app = web.Application()
    app.router.add_get("/", route_index)
    app.router.add_get("/test", route_test)
    app.router.add_get("/admin", route_admin)

    app.router.add_get("/api/tests/active", api_active_tests)
    app.router.add_get("/api/test/{id}", api_test_details)
    app.router.add_get("/api/results/me", api_user_results)
    app.router.add_get("/api/user/stats", api_user_stats)
    app.router.add_post("/api/submit", api_submit)

    app.router.add_post("/api/admin/login", api_admin_login)
    app.router.add_post("/api/admin/save", api_admin_save)
    app.router.add_get("/api/admin/tests", api_admin_tests)
    app.router.add_post("/api/admin/activate/{id}", api_admin_activate)
    app.router.add_delete("/api/admin/test/{id}", api_admin_delete_test)
    app.router.add_get("/api/admin/monitoring", api_admin_monitoring)
    app.router.add_get("/api/admin/results", api_admin_results)
    app.router.add_get("/api/admin/export", api_export_excel)
    app.router.add_get("/api/admin/export/all-by-test.zip", api_export_all_tests_zip)

    app.router.add_static("/static", os.path.join(BASE_DIR, "static"))

    handler = SimpleRequestHandler(dispatcher=dp, bot=bot)
    handler.register(app, path=WEBHOOK_PATH)
    setup_application(app, dp, bot=bot)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()

    if os.getenv("RENDER_EXTERNAL_URL"):
        webhook_url = f"{BASE_URL}{WEBHOOK_PATH}"
        await bot.set_webhook(webhook_url)
        print(f"DEBUG: Webhook o'rnatildi: {webhook_url}")
    else:
        print(f"DEBUG: Sayt ishlamoqda: http://localhost:{PORT}/admin")
        try:
            await bot.delete_webhook(drop_pending_updates=True)
            print("DEBUG: Bot polling rejimida ishga tushdi.")
            await dp.start_polling(bot)
        except Exception as e:
            print(f"DEBUG: Bot ishga tushmadi: {e}")
            await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(start_all()) 
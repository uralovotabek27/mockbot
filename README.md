# Matematika Mock Test Bot + Mini App

Bu tizim Telegram Mini App yordamida mock testlarni o'tkazish, javoblarni tekshirish va statistikani yuritish uchun mo'ljallangan.

## Tizim tarkibi
- **Bot**: Javoblarni qabul qiladi, ballarni hisoblaydi va natijalarni bazaga saqlaydi.
- **Mini App (Sayt)**: Foydalanuvchilar javoblarini kiritishi uchun qulay interfeys.
- **Baza (SQLite)**: Testlar va natijalarni saqlaydi.
- **Statistika**: O'tgan testlar bilan solishtirish va Excel hisobot.

## Qanday ishga tushiriladi?

1.  **Kutubxonalarni o'rnating:**
    ```bash
    pip install -r requirements.txt
    ```

2.  **Sozlamalarni kiriting (.env):**
    `.env` faylini oching va quyidagilarni to'ldiring:
    - `BOT_TOKEN`: @BotFather dan olingan kod.
    - `ADMIN_ID`: Sizning Telegram ID raqamingiz (admin bo'lish uchun).
    - `WEB_APP_URL`: Mini App manzili (masalan, ngrok orqali olingan HTTPS manzil).

3.  **Serverni ishga tushiring (Sayt uchun):**
    ```bash
    python server.py
    ```

4.  **Botni ishga tushiring:**
    ```bash
    python bot.py
    ```

## Admin buyruqlari
- `/new_test` - Yangi test yaratish yo'riqnomasi.
- `/results` - Oxirgi test natijalarini Excel formatida olish.
- `ADMIN_SET_ANSWERS Test_1 | 1:A, 2:B, ..., 36:a=10;b=20` - Test javoblarini o'rnatish.

## Test tuzilishi
- 1-35 savollar: Bir tanlovli (A, B, C, D).
- 36-45 savollar: Har birida 2 tadan javob (a va b).

# Kahani4U — video maker

Code that turns written Hindi stories into narrated videos for the YouTube channel **Kahani4U** (@Kahani4UHindi).
Only the code lives here. Story scripts are encrypted (`scripts/*.json.enc`), and finished videos are not stored in
this repository — they are uploaded straight to YouTube. All stories and characters are fictional.

Daily: `.github/workflows/daily.yml` (18:11 IST) makes the next 2 stories and uploads them.
Secrets needed: `CF_ACCOUNT_ID`, `CF_API_TOKEN`, `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`, `SCRIPT_KEY`.

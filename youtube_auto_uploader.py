import io
import os
import re
from datetime import datetime, timedelta, timezone
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaFileUpload

AUTH_BASE = "".join(["https://www.googleapis", ".com/auth/"])
TOKEN_ENDPOINT = "".join(["https://oauth2.googleapis", ".com/token"])

SCOPES = [
    AUTH_BASE + "youtube.upload",
    AUTH_BASE + "drive.readonly",
    AUTH_BASE + "spreadsheets",
]

SPREADSHEET_ID = os.environ["SPREADSHEET_ID"]
SHEET_NAME = "Shorts Queue"
IST = timezone(timedelta(hours=5, minutes=30))

def get_credentials():
    creds = Credentials(
        token=None,
        refresh_token=os.environ["GOOGLE_REFRESH_TOKEN"],
        token_uri=TOKEN_ENDPOINT,
        client_id=os.environ["GOOGLE_CLIENT_ID"],
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
        scopes=SCOPES,
    )
    creds.refresh(Request())
    return creds

def extract_file_id(drive_url: str) -> str:
    match = re.search(r"/d/([a-zA-Z0-9_-]+)", drive_url)
    if not match:
        raise ValueError(f"Could not extract Drive File ID from: {drive_url}")
    return match.group(1)


def parse_ist_to_iso_utc(ist_str: str) -> str:
    clean_str = ist_str.replace("IST", "").strip()
    dt_ist = datetime.strptime(clean_str, "%Y-%m-%d %H:%M").replace(tzinfo=IST)
    # Ensure publishAt is at least 15 minutes in the future as required by YouTube API
    min_future = datetime.now(timezone.utc) + timedelta(minutes=15)
    dt_utc = max(dt_ist.astimezone(timezone.utc), min_future)
    return dt_utc.strftime("%Y-%m-%dT%H:%M:%SZ")


def download_from_drive(drive_service, file_id: str, output_path: str):
    request = drive_service.files().get_media(fileId=file_id)
    with io.FileIO(output_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()


def upload_to_youtube(youtube_service, file_path: str, title: str, description: str, tags: list[str], publish_at: str) -> str:
    body = {
        "snippet": {
            "title": title[:100],
            "description": description,
            "tags": tags,
            "categoryId": "28",  # Science & Technology
        },
        "status": {
            "privacyStatus": "private",
            "publishAt": publish_at,
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(file_path, mimetype="video/mp4", chunksize=-1, resumable=True)
    request = youtube_service.videos().insert(part="snippet,status", body=body, media_body=media)

    response = None
    while response is None:
        _, response = request.next_chunk()
    return response["id"]


def main():
    creds = get_credentials()
    sheets = build("sheets", "v4", credentials=creds)
    drive = build("drive", "v3", credentials=creds)
    youtube = build("youtube", "v3", credentials=creds)

    result = sheets.spreadsheets().values().get(
        spreadsheetId=SPREADSHEET_ID,
        range=f"{SHEET_NAME}!A2:I"
    ).execute()
    rows = result.get("values", [])

    if not rows:
        print("No rows found in Shorts Queue.")
        return

    for idx, row in enumerate(rows, start=2):
        # Pad row to ensure at least 9 columns (A through I)
        row += [""] * (9 - len(row))
        title, filename, description, tags_raw, post_time, _, drive_link, status, _ = row

        if status.strip() != "Uploaded to Drive":
            continue

        print(f"Processing row {idx}: {title}")
        local_video = filename.strip() or f"short_{idx}.mp4"

        try:
            file_id = extract_file_id(drive_link)
            download_from_drive(drive, file_id, local_video)

            tags = [t.strip().lstrip("#") for t in tags_raw.replace(",", " ").split() if t.strip()]
            publish_at = parse_ist_to_iso_utc(post_time)

            video_id = upload_to_youtube(youtube, local_video, title, description, tags, publish_at)
            print(f"Scheduled YouTube Video ID: {video_id} for {publish_at}")

            # Update Column H (Status) to "Scheduled"
            sheets.spreadsheets().values().update(
                spreadsheetId=SPREADSHEET_ID,
                range=f"{SHEET_NAME}!H{idx}",
                valueInputOption="RAW",
                body={"values": [["Scheduled"]]},
            ).execute()
        finally:
            if os.path.exists(local_video):
                os.remove(local_video)


if __name__ == "__main__":
    main()

import os
import json
import shutil
import logging
import pathlib
import subprocess

from google.cloud import storage

from common import dbintegeration as db
from common.config import Config

cfg = Config()

storage_client = storage.Client()


# =========================================
# CLOUD RUN JOB ENTRY
# =========================================
def process_optimize_video(params):

    video_id = params.get("videoID")

    if not video_id:
        raise Exception("videoId is required")

    return optimize_video(video_id)


# =========================================
# MAIN VIDEO OPTIMIZATION
# =========================================
def optimize_video(video_id):

    project_id = 0

    base_path = pathlib.Path("/tmp") / str(video_id)

    try:

        video_urls = db.GetProjectVideoUrls(video_id)

        if not video_urls:
            raise Exception("No video URL found")

        for item in video_urls:

            video_url = item.Url
            project_id = item.ProjectId

            db.InsertLogs(
                project_id,
                video_id,
                "vaoptimizevideo",
                "optimize video start",
                "start"
            )

            # =========================================
            # CREATE TEMP DIRECTORY
            # =========================================
            remove_dirs(video_id)

            base_path.mkdir(parents=True, exist_ok=True)

            preview_path = base_path / f"Preview_{video_id}.mp4"

            # =========================================
            # FFMPEG OPTIMIZATION
            # =========================================
            ffmpeg_cmd = [
                "ffmpeg",
                "-y",
                "-protocol_whitelist",
                "file,http,https,tcp,tls",
                "-i",
                video_url,
                "-vf",
                (
                    "scale=1280:720:"
                    "force_original_aspect_ratio=decrease,"
                    "pad=1280:720:(ow-iw)/2:(oh-ih)/2,"
                    "setsar=1,"
                    "fps=24"
                ),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "23",
                "-c:a",
                "aac",
                "-movflags",
                "+faststart",
                str(preview_path)
            ]

            db.InsertLogs(
                project_id,
                video_id,
                "vaoptimizevideo",
                "ffmpeg processing start",
                "start"
            )

            result = subprocess.run(
                ffmpeg_cmd,
                capture_output=True,
                text=True
            )

            if result.returncode != 0:
                raise Exception(result.stderr)

            db.InsertLogs(
                project_id,
                video_id,
                "vaoptimizevideo",
                "ffmpeg processing end",
                "end"
            )

            if not preview_path.exists():
                raise Exception("Preview video was not generated")

            # =========================================
            # UPLOAD TO GCS
            # =========================================
            upload_url = gcs_upload_preview(
                project_id,
                video_id,
                str(preview_path)
            )

            db.UpdateVideoPreviewUrl(video_id, upload_url)

            db.InsertLogs(
                project_id,
                video_id,
                "vaoptimizevideo",
                "optimize video completed",
                "end"
            )

        return "success"

    except Exception as e:

        logging.exception("Optimize video failed")

        db.InsertLogs(
            project_id,
            video_id,
            "vaoptimizevideo",
            str(e),
            "exception"
        )

        return "error"

    finally:

        remove_dirs(video_id)


# =========================================
# GCS UPLOAD
# =========================================
def gcs_upload_preview(project_id, video_id, file_path):

    db.InsertLogs(
        project_id,
        video_id,
        "vaoptimizevideo",
        "gcs upload start",
        "start"
    )

    ext = pathlib.Path(file_path).suffix

    object_name = (
        f"{cfg.GCS_DIRECTORY}/"
        f"{project_id}/"
        f"Preview_{video_id}{ext}"
    )

    bucket = storage_client.bucket(cfg.GCS_BUCKET_NAME)

    blob = bucket.blob(object_name)

    blob.upload_from_filename(
        file_path,
        content_type="video/mp4"
    )

    blob.make_public()

    db.InsertLogs(
        project_id,
        video_id,
        "vaoptimizevideo",
        "gcs upload end",
        "end"
    )

    return blob.public_url


# =========================================
# REMOVE TEMP DIRECTORY
# =========================================
def remove_dirs(video_id):

    path = pathlib.Path("/tmp") / str(video_id)

    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
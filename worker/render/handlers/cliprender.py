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

TEMP_DIR = "/tmp"


def process_iclip_render(params):
    video_id = params["videoID"]
    clip_id = params["clipID"]
    user_id = params.get("userID")

    project_id = 0

    try:
        
        video_urls = db.GetProjectVideoUrls(video_id)

        video_url = None

        for item in video_urls:
            video_url = item.Url
            project_id = item.ProjectId
            break
        db.InsertLogs(project_id,video_id,"vaicliprender","RenderClipsProcess","start")
        if not video_url:
            db.InsertLogs(project_id,video_id,"vaicliprender","video url not found","info")
            raise Exception("Video URL not found")

        clips = db.GetClipByID(clip_id)

        for clip in clips:

            if clip.Url:
                continue

            working_dir = create_dirs(project_id, clip_id)

            ext = video_url.split(".")[-1].split("?")[0]
            output_file = os.path.join(
                working_dir,
                f"IClip_{clip.ID}.{ext}"
            )

            start_time = float(clip.StartTime)
            duration = float(clip.Duration)

            db.InsertLogs(project_id,video_id,"vaicliprender",f"Subclipping using ffmpeg, start_time: {start_time}, duration: {duration}","start")
            command = [
                "ffmpeg",
                "-y",

                # Fast seek
                "-ss", str(start_time),

                # Input
                "-i", video_url,

                # Duration
                "-t", str(duration),

                # Fast stream copy
                "-map", "0:v:0",
                "-map", "0:a?",
                "-c", "copy",

                # Timestamp safety
                "-avoid_negative_ts", "make_zero",
                "-reset_timestamps", "1",

                output_file
            ]

            result = subprocess.run(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True
            )
            db.InsertLogs(project_id,video_id,"vaicliprender",f"Subclipping using ffmpeg, start_time: {start_time}, duration: {duration}","end")
            if result.returncode != 0:
                db.InsertLogs(project_id,video_id,"vaicliprender",f"FFmpeg clip rendering failed: {result.stderr}","exception")
                logging.error(result.stderr)
                raise Exception("FFmpeg clip rendering failed")

            if not os.path.exists(output_file):
                raise Exception("Clip output file not generated")

            upload_url = upload_clip_to_gcs(
                project_id,
                video_id,
                clip.ID,
                output_file,
                ext
            )

            db.UpdateClipUrl(
                clip.ID,
                upload_url,
                int(clip.Duration)
            )

            notify_iclip_rendered(project_id, clip.ID)

            db.InsertLogs(project_id,video_id,"vaicliprender","RenderClipsProcess","end")

        remove_dirs(project_id, clip_id)
        db.UpdateVideoRenderingStatus(video_id)
        return {
            "success": True
        }

    except Exception as e:

        db.InsertLogs(project_id,video_id,"vaicliprender",f"Clip rendering failed: {e}","exception")
        logging.exception("IClip rendering failed")

        try:
            remove_dirs(project_id, clip_id)
        except Exception:
            pass

        try:
            db.UpdateVideoRenderingStatus(video_id)
        except Exception:
            pass 
        raise


def upload_clip_to_gcs(project_id, video_id, clip_id, local_file, ext):
    db.InsertLogs(project_id,video_id,"vaicliprender",f"Uploading subclip to GCP","start")
    bucket = storage_client.bucket(cfg.GCS_BUCKET_NAME)

    object_name = (
        f"{cfg.GCS_DIRECTORY}/"
        f"{project_id}/"
        f"IClips_{video_id}/"
        f"IClip_{clip_id}.{ext}"
    )

    blob = bucket.blob(object_name)

    blob.upload_from_filename(
        local_file,
        content_type=f"video/{ext}"
    )

    blob.make_public()

    logging.info(blob.public_url)
    db.InsertLogs(project_id,video_id,"vaicliprender",f"Uploading subclip to GCP","end")
    return blob.public_url


def notify_iclip_rendered(project_id, clip_id):

    import requests

    requests.get(
        url=f"{cfg.WebAppUrl}/Home/IClipRendered",
        params={
            "projectID": project_id,
            "clipID": clip_id
        },
        timeout=30
    )
 


def create_dirs(project_id, clip_id):

    path = os.path.join(
        TEMP_DIR,
        str(project_id),
        str(clip_id)
    )

    os.makedirs(path, exist_ok=True)

    return path


def remove_dirs(project_id, clip_id):

    path = os.path.join(
        TEMP_DIR,
        str(project_id)
    )

    if os.path.exists(path):
        shutil.rmtree(path)
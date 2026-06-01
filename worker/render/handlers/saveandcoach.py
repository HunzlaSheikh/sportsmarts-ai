import logging
import shutil
import os
import json
import pathlib
import subprocess
import traceback
import requests

from google.cloud import storage
from PIL import Image 
from common import dbintegeration as db
from common.config import Config

cfg = Config() 
storage_client = storage.Client()


# =========================================================
# ENTRY POINT (CLOUD RUN JOB)
# =========================================================
def prrocess_mergeclips(params):
    """
    Cloud Run Job entry point.
    Expects environment variable or direct JSON input.
    """

    try:  
        projectID = params["projectID"]
        userID = params.get("userID")
        mergeType = params["mergeType"]
        analysisId = params.get("analysisId")
        cameraAngle = params.get("cameraAngle")

        RenderClipsProcess(projectID, userID, analysisId)

    except Exception as e:
        logging.exception("Cloud Run Job failed")
        raise


# =========================================================
# MAIN RENDER PIPELINE (UNCHANGED LOGIC)
# =========================================================
def RenderClipsProcess(projectID, userID, analysisId):

    primayVideoID = 0
    temp_files = []

    try:
        analysisTitle = db.GetAnalysisTitleById(analysisId).replace("&", "and")
        projectName = db.GetProjectNameById(projectID).replace("&", "and")

        db.InsertLogs(projectID, 0, "Final Clip Rendering", "ProjectRenderingStatus", "start")

        primaryVideo = db.GetProjectPrimaryVideo(projectID)
        projectVideos = db.GetProjectVideoCount(projectID)

        for pv in primaryVideo:
            primayVideoID = pv.ID
            videoWidth = pv.Width
            videoHeight = pv.Height
            videoFps = int(pv.Fps or 25)
            videoUrl = pv.Url
            break

        if not videoWidth or not videoHeight:
            videoWidth = 1280
            videoHeight = 720

        # -----------------------------
        # CLEAN + CREATE DIR
        # -----------------------------
        remove_dirs(projectID, 0, analysisId)
        make_dirs(projectID, 0, analysisId)

        basePath = os.path.join(str(pathlib.Path(__file__).parent), str(analysisId))
        os.makedirs(basePath, exist_ok=True)

        clips = db.GetAnalysisClips(analysisId)
        concat_entries = []

        # =====================================================
        # PROCESS EACH CLIP
        # =====================================================
        for idx, clip in enumerate(clips, start=1):

            if not clip.Url or clip.Url in ("Error", "retry limit reached"):
                clip.Url = IClipRendering(
                    projectID, clip.VideoID, clip.ID,
                    videoWidth, videoHeight, analysisId, 1
                )

            if clip.Url in ("Error", "retry limit reached"):
                raise Exception(f"Clip {clip.ID} failed")

            src_path = os.path.join(basePath, f"clip_{idx}.mp4")
            GCSDownloadInputVideo(projectID, 0, clip.Url, src_path, analysisId)
            temp_files.append(src_path)

            pre_path = os.path.join(basePath, f"clip_{idx}_pre.mp4")

            if projectVideos > 1:
                ffmpeg_preprocess = [
                    "ffmpeg", "-y",
                    "-fflags", "+genpts",
                    "-i", src_path,
                    "-vf",
                    f"scale={videoWidth}:{videoHeight}:force_original_aspect_ratio=decrease,"
                    f"pad={videoWidth}:{videoHeight}:(ow-iw)/2:(oh-ih)/2,setsar=1",
                    "-r", str(videoFps),
                    "-vsync", "cfr",
                    "-pix_fmt", "yuv420p",
                    "-c:v", "libx264",
                    "-preset", "ultrafast",
                    "-crf", "28",
                    "-c:a", "aac",
                    "-shortest",
                    pre_path
                ]
                subprocess.run(ffmpeg_preprocess, check=True)
            else:
                pre_path = src_path

            temp_files.append(pre_path)
            concat_entries.append(f"file '{os.path.relpath(pre_path, start=basePath)}'")

        # =====================================================
        # CONCAT FILE
        # =====================================================
        concat_file = os.path.join(basePath, f"concat_{analysisId}.txt")

        with open(concat_file, "w") as f:
            f.write("\n".join(concat_entries))

        temp_files.append(concat_file)

        GCSUploadUrlFile(projectID, 0, f"concat_{analysisId}.txt", analysisId)

        # =====================================================
        # FINAL CONCAT
        # =====================================================
        final_video_path = os.path.join(basePath, f"RenderClipVideo_{analysisId}.mp4")

        ffmpeg_concat = [
            "ffmpeg", "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", concat_file,
            "-c", "copy",
            "-movflags", "+faststart",
            final_video_path
        ]

        subprocess.run(ffmpeg_concat, check=True)

        # =====================================================
        # UPLOAD
        # =====================================================
        uploadUrl = GCSUpload(
            projectID, primayVideoID,
            "RenderClipVideo", "mp4", analysisId
        )

        generate_thumbnail(final_video_path, primayVideoID, projectID, analysisId)

        thumbnailUploadUrl = GCSThumbnailUpload(
            projectID, primayVideoID,
            "RenderClipVideo", analysisId
        )

        db.UpdateAnalysisRenderClipUrl(
            projectID, analysisId, uploadUrl, thumbnailUploadUrl
        )

        SendNotification(
            userID, projectID, analysisId,
            f"Analysis {analysisTitle} completed",
            "success"
        )

        return "success"

    except Exception as e:
        tb = traceback.format_exc()
        db.InsertLogs(projectID, 0, "ERROR", tb, "exception")
        db.UpdateAnalysisStatus(analysisId, 3)

        SendNotification(userID, projectID, analysisId, str(e), "error")

        return f"Error: {e}"

    finally:
        for f in temp_files:
            if os.path.exists(f):
                os.remove(f)

        remove_dirs(projectID, 0, analysisId)


# =========================================================
# ICLIP RENDERING (OPTIMIZED FFmpeg ONLY)
# =========================================================
def IClipRendering(projectID, videoID, clipID, videoWidth, videoHeight, analysisId, retry):

    if retry > 3:
        return "retry limit reached"

    try:
        videoUrls = db.GetProjectVideoUrls(videoID)

        videoUrl = None
        for v in videoUrls:
            videoUrl = v.Url
            projectID = v.ProjectId

        clips = db.GetClipByID(clipID)

        basePath = os.path.join(str(pathlib.Path(__file__).parent), str(analysisId))
        os.makedirs(basePath, exist_ok=True)

        for clip in clips:

            clip_dir = os.path.join(basePath, str(clipID))
            os.makedirs(clip_dir, exist_ok=True)

            output_file = os.path.join(
                clip_dir,
                f"IClip_{clip.ID}.mp4"
            )

            command = [
                "ffmpeg", "-y",
                "-ss", str(float(clip.StartTime)),
                "-i", videoUrl,
                "-t", str(float(clip.Duration)),
                "-c", "copy",
                "-avoid_negative_ts", "make_zero",
                "-reset_timestamps", "1",
                output_file
            ]

            subprocess.run(command, check=True)

            uploadUrl = GCSClipUpload(
                projectID, videoID, clip.ID,
                "IClip", "mp4", analysisId
            )

            db.UpdateClipUrl(clipID, uploadUrl, int(clip.Duration))

            return uploadUrl

    except Exception as e:
        removeiclipdirs(projectID, videoID, clipID, analysisId)
        logging.exception(e)
        return "Error"


# =========================================================
# KEEP YOUR EXISTING HELPERS (SIMPLIFIED WHERE POSSIBLE)
# =========================================================

def GCSUpload(projectID, videoID, uploadFileName, ext, analysisId):
    bucket = storage_client.bucket(cfg.GCS_BUCKET_NAME)
    object_name = f"{cfg.GCS_DIRECTORY}/{projectID}/{uploadFileName}_{analysisId}.{ext}"
    blob = bucket.blob(object_name)

    local_file = os.path.join(str(pathlib.Path(__file__).parent), str(analysisId),
                               f"{uploadFileName}_{analysisId}.{ext}")

    blob.upload_from_filename(local_file, content_type=f"video/{ext}")
    return f"https://storage.googleapis.com/{cfg.GCS_BUCKET_NAME}/{object_name}"


def GCSClipUpload(projectID, videoID, clipID, uploadFileName, ext, analysisId):
    bucket = storage_client.bucket(cfg.GCS_BUCKET_NAME)
    object_name = f"{cfg.GCS_DIRECTORY}/{projectID}/IClips_{videoID}/{uploadFileName}_{clipID}.{ext}"
    blob = bucket.blob(object_name)

    file_path = os.path.join(str(pathlib.Path(__file__).parent), str(analysisId), str(clipID),
                             f"{uploadFileName}_{clipID}.{ext}")

    blob.upload_from_filename(file_path, content_type=f"video/{ext}")

    return f"https://storage.googleapis.com/{cfg.GCS_BUCKET_NAME}/{object_name}"

def GCSDownloadInputVideo(projectID, videoID, url, video_path, analysisId):
    try:
        db.InsertLogs(
            projectID, videoID, "vafinalcliprender",
            f"AnalysisId: {analysisId}, download clip video, url: {url}",
            "start"
        )

        if not url:
            raise ValueError("Empty URL provided for download")

        # safer split handling
        if cfg.GCS_BUCKET_NAME not in url:
            raise ValueError(f"Invalid GCS URL: {url}")

        object_path = url.split(f"{cfg.GCS_BUCKET_NAME}/", 1)[1]

        bucket = storage_client.bucket(cfg.GCS_BUCKET_NAME)
        blob = bucket.blob(object_path)

        os.makedirs(os.path.dirname(video_path), exist_ok=True)

        blob.download_to_filename(video_path)

        db.InsertLogs(
            projectID, videoID, "vafinalcliprender",
            f"AnalysisId: {analysisId}, download clip video completed",
            "end"
        )

    except Exception as e:
        db.InsertLogs(
            projectID, videoID, "vafinalcliprender",
            f"Download failed: {str(e)}",
            "exception"
        )
        raise

def generate_thumbnail(url, videoId, projectId, analysisId):

    try:
        thumb_interval = 6.0
        newsize_width = 120
        newsize_height = 150

        db.InsertLogs(
            projectId, videoId, "vafinalcliprender",
            f"AnalysisId: {analysisId}, Generate Thumbnail start",
            "stuck"
        )

        # --------------------------------------------------
        # STEP 1: Get duration using ffprobe (FAST + reliable)
        # --------------------------------------------------
        probe_cmd = [
            "ffprobe",
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            url
        ]

        result = subprocess.run(probe_cmd, capture_output=True, text=True)
        duration = float(result.stdout.strip())

        # --------------------------------------------------
        # STEP 2: adjust interval logic (same as yours)
        # --------------------------------------------------
        if duration >= 900:
            thumb_interval = 60.0
        elif duration >= 450:
            thumb_interval = 30.0
        elif duration >= 275:
            thumb_interval = 15.0
        elif duration >= 180:
            thumb_interval = 8.0

        thumb_count = duration / thumb_interval

        if thumb_count > 20:
            thumb_interval = duration / 20
            thumb_count = duration / thumb_interval

        filePath = os.path.join(str(pathlib.Path(__file__).parent), str(analysisId))
        os.makedirs(filePath, exist_ok=True)

        all_thumbs = []

        # --------------------------------------------------
        # STEP 3: extract frames using FFmpeg ONLY
        # --------------------------------------------------

        def extract_frame(time_sec, output_path):
            cmd = [
                "ffmpeg",
                "-y",
                "-ss", str(time_sec),
                "-i", url,
                "-frames:v", "1",
                "-vf", f"scale={newsize_width}:{newsize_height}",
                output_path
            ]
            subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # FIRST FRAME
        first_frame_path = os.path.join(filePath, "thumb_0.jpg")
        extract_frame(0.1, first_frame_path)
        all_thumbs.append(Image.open(first_frame_path))

        # INTERMEDIATE FRAMES
        for i in range(int(thumb_count)):
            frame_at = (i * thumb_interval) + (thumb_interval / 2)

            if frame_at >= duration:
                continue

            try:
                frame_path = os.path.join(filePath, f"thumb_{i+1}.jpg")
                extract_frame(frame_at, frame_path)
                all_thumbs.append(Image.open(frame_path))

            except Exception as e:
                db.InsertLogs(
                    projectId, 0, "vafinalcliprender",
                    f"Thumbnail frame error at {i}: {str(e)}",
                    "info"
                )

        # --------------------------------------------------
        # STEP 4: merge images (same logic as yours)
        # --------------------------------------------------
        widths, heights = zip(*(i.size for i in all_thumbs))
        total_width = sum(widths)
        max_height = max(heights)

        new_im = Image.new("RGB", (total_width, max_height))

        x_offset = 0
        for im in all_thumbs:
            new_im.paste(im, (x_offset, 0))
            x_offset += im.size[0]

        output_path = os.path.join(filePath, f"RenderClipVideo_{analysisId}.jpeg")
        new_im.save(output_path)

        db.InsertLogs(
            projectId, 0, "vafinalcliprender",
            f"Thumbnail generated: {output_path}",
            "end"
        )

        # cleanup temp thumbs
        for i in range(len(all_thumbs)):
            try:
                os.remove(os.path.join(filePath, f"thumb_{i}.jpg"))
            except:
                pass

    except Exception as e:
        db.InsertLogs(
            projectId, 0, "vafinalcliprender",
            f"Thumbnail error: {str(e)}",
            "exception"
        )

def GCSUploadUrlFile(projectID, videoID, uploadFileName, analysisId):
    bucket = storage_client.bucket(cfg.GCS_BUCKET_NAME)
    object_name = f"{cfg.GCS_DIRECTORY}/{projectID}/{uploadFileName}"
    blob = bucket.blob(object_name)

    local_file = os.path.join(str(pathlib.Path(__file__).parent), str(analysisId), uploadFileName)

    blob.upload_from_filename(local_file)
    return f"https://storage.googleapis.com/{cfg.GCS_BUCKET_NAME}/{object_name}"


def GCSThumbnailUpload(projectID, videoID, uploadFileName, analysisId):
    bucket = storage_client.bucket(cfg.GCS_BUCKET_NAME)
    object_name = f"{cfg.GCS_DIRECTORY}/{projectID}/{uploadFileName}_{analysisId}.jpeg"
    blob = bucket.blob(object_name)

    local_file = os.path.join(str(pathlib.Path(__file__).parent), str(analysisId),
                               f"{uploadFileName}_{analysisId}.jpeg")

    blob.upload_from_filename(local_file, content_type="image/jpeg")
    return f"https://storage.googleapis.com/{cfg.GCS_BUCKET_NAME}/{object_name}"


# =========================================================
# SIMPLE HELPERS
# =========================================================

def remove_dirs(projectId, videoId, analysisId):
    path = os.path.join(str(pathlib.Path(__file__).parent), str(analysisId))
    if os.path.exists(path):
        shutil.rmtree(path)


def make_dirs(projectId, videoId, analysisId):
    path = os.path.join(str(pathlib.Path(__file__).parent), str(analysisId))
    os.makedirs(path, exist_ok=True)


def removeiclipdirs(projectId, videoId, clipId, analysisId):
    path = os.path.join(str(pathlib.Path(__file__).parent), str(analysisId), str(clipId))
    if os.path.exists(path):
        shutil.rmtree(path)

def SendNotification(userID, projectId, analysisId, notification, status):

    try:
        db.InsertLogs(
            projectId, 0, "vafinalcliprender",
            f"AnalysisId: {analysisId}, SendNotification start",
            "start"
        )

        parameters = {
            "userId": userID,
            "projectId": projectId,
            "analysisId": analysisId,
            "notification": notification,
            "status": status
        }

        requests.get(
            url=cfg.WebAppUrl + "/Home/ReceiveNotification",
            params=parameters,
            timeout=5
        )

        db.InsertLogs(
            projectId, 0, "vafinalcliprender",
            f"AnalysisId: {analysisId}, SendNotification end",
            "end"
        )

        return "success"

    except Exception as e:
        db.InsertLogs(
            projectId, 0, "vafinalcliprender",
            f"SendNotification failed: {str(e)}",
            "exception"
        )
        return "failed"
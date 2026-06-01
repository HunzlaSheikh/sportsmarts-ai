import logging
import shutil
import os
import json
import pathlib
import subprocess
import traceback
import requests
import uuid
import ffmpeg

from multiprocessing import Process
from google.cloud import storage
from PIL import Image

from common import dbintegeration as db
from common.config import Config

cfg = Config()
storage_client = storage.Client()


# =========================================================
# ENTRY POINT (CLOUD RUN JOB)
# =========================================================
def process_mergevideos(params):

    projectID = params["projectID"]
    cameraAngle = params.get("cameraAngle")

    try:

        logging.info(
            f"Starting merge videos job. "
            f"ProjectID={projectID}, CameraAngle={cameraAngle}"
        ) 
        p = Process(
            target=MergeVideos,
            args=(projectID, cameraAngle)
        )

        p.start()
        p.join()

        if p.exitcode != 0:
            raise Exception(f"Merge process failed with exit code {p.exitcode}")

        logging.info("Merge videos completed successfully")

        return {
            "success": True,
            "message": "Merge videos completed"
        }

    except Exception as e:

        logging.error(str(e))
        logging.error(traceback.format_exc())

        db.InsertLogs(
            projectID,
            0,
            "mergingvideos",
            f"process_mergevideos exception: {str(e)}",
            "exception"
        )

        raise


# =========================================================
# MAIN MERGE LOGIC
# =========================================================
def MergeVideos(projectId, cameraAngle):

    db.InsertLogs(projectId, 0, "mergingvideos", "MergeVideos", "start")

    temp_files = []

    try:

        remove_merge_video_dirs(projectId, 0)
        make_merge_video_dirs(projectId, 0)

        base_path = pathlib.Path(__file__).parent

        stat = shutil.disk_usage(base_path)

        db.InsertLogs(
            projectId,
            0,
            "mergingvideos",
            f"disk total={stat.total / 1024 / 1024 / 1024}GB, "
            f"free={stat.free / 1024 / 1024 / 1024}GB",
            "info"
        )

        filePath = os.path.join(
            str(base_path),
            f"MergeVideos_{projectId}"
        )

        videos = db.GetMergingVideos(projectId, cameraAngle)

        urls = []

        db.InsertLogs(
            projectId,
            0,
            "mergingvideos",
            f"merge videos count={len(videos)}",
            "info"
        )

        primaryVideo = db.GetProjectPrimaryVideoForMerge(
            projectId,
            cameraAngle
        )

        primaryVideoMerging = 1

        videoWidth = None
        videoHeight = None
        videoFps = 25
        ext = "mp4"

        # =====================================================
        # PRIMARY VIDEO INFO USING FFMPEG PROBE
        # =====================================================
        for pv in primaryVideo:

            if pv.IsMerging != 1:

                probe = ffmpeg.probe(pv.Url)

                stream = next(
                    s for s in probe["streams"]
                    if s["codec_type"] == "video"
                )

                videoWidth = int(stream["width"])
                videoHeight = int(stream["height"])

                fps_raw = stream.get("r_frame_rate", "25/1")
                videoFps = int(eval(fps_raw))

                ext = str(pv.Url.split(".")[-1])

                primaryVideoMerging = pv.IsMerging
                primaryVideoUrl = pv.Url
                primaryVideoId = pv.ID

                break

            else:

                for video in videos:

                    probe = ffmpeg.probe(video.Url)

                    stream = next(
                        s for s in probe["streams"]
                        if s["codec_type"] == "video"
                    )

                    videoWidth = int(stream["width"])
                    videoHeight = int(stream["height"])

                    fps_raw = stream.get("r_frame_rate", "25/1")
                    videoFps = int(eval(fps_raw))

                    ext = str(video.Url.split(".")[-1])

                    break

                primaryVideoId = pv.ID
                break

        db.InsertLogs(
            projectId,
            0,
            "mergingvideos",
            f"main video width={videoWidth}, "
            f"height={videoHeight}, fps={videoFps}",
            "info"
        )

        if primaryVideoMerging != 1:
            urls.append(f"file '{primaryVideoUrl}'")

        mergerVidFileName = str(uuid.uuid4())

        # =====================================================
        # CHECK IF RESIZE REQUIRED
        # =====================================================
        isNeedToBeResized = False

        for video in videos:

            try:

                probe = ffmpeg.probe(video.Url)

                stream = next(
                    s for s in probe["streams"]
                    if s["codec_type"] == "video"
                )

                height = int(stream["height"])

                if height != videoHeight:
                    isNeedToBeResized = True
                    break

            except Exception as e:

                db.InsertLogs(
                    projectId,
                    0,
                    "mergingvideos",
                    f"probe failed for {video.ID}: {str(e)}",
                    "exception"
                )

        db.InsertLogs(
            projectId,
            0,
            "mergingvideos",
            f"isNeedToBeResized={isNeedToBeResized}",
            "info"
        )

        # =====================================================
        # NO RESIZE REQUIRED
        # =====================================================
        if not isNeedToBeResized:

            for video in videos:
                urls.append(f"file '{video.Url}'")

            concat_file = os.path.join(
                filePath,
                f"inputUrls{projectId}.txt"
            )

            with open(concat_file, "w") as f:
                for line in urls:
                    f.write(line + "\n")

            db.InsertLogs(
                projectId,
                0,
                "mergingvideos",
                "merge video using ffmpeg",
                "start"
            )

            output_file = os.path.join(
                filePath,
                f"MergeVideo_{projectId}.{ext}"
            )

            result = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-protocol_whitelist",
                    "file,http,https,tcp,tls",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    concat_file,

                    "-c:v",
                    "libx264",

                    "-preset",
                    "veryfast",

                    "-crf",
                    "23",

                    "-c:a",
                    "aac",

                    "-b:a",
                    "192k",

                    output_file
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True
            )

            db.InsertLogs(
                projectId,
                0,
                "mergingvideos",
                f"ffmpeg output: {result.stdout}",
                "info"
            )

            db.InsertLogs(
                projectId,
                0,
                "mergingvideos",
                "merge video using ffmpeg",
                "end"
            )

            if not os.path.exists(output_file):
                raise Exception("Merged video not generated")

            videoUrl = GCSMergeVideoUpload(
                projectId,
                0,
                mergerVidFileName,
                ext
            )

        # =====================================================
        # RESIZE REQUIRED
        # =====================================================
        else:

            for video in videos:

                db.InsertLogs(
                    projectId,
                    0,
                    "mergingvideos",
                    f"resizing video={video.ID}",
                    "start"
                )

                resize_output = os.path.join(
                    filePath,
                    f"video_{video.ID}_resize.{ext}"
                )

                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",

                        "-i",
                        video.Url,

                        "-vf",
                        (
                            f"scale={videoWidth}:{videoHeight}:"
                            f"force_original_aspect_ratio=decrease,"
                            f"pad={videoWidth}:{videoHeight}:"
                            f"(ow-iw)/2:(oh-ih)/2,"
                            f"setsar=1,"
                            f"fps={videoFps}"
                        ),

                        "-c:v",
                        "libx264",

                        "-preset",
                        "ultrafast",

                        "-c:a",
                        "aac",

                        resize_output
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True
                )

                temp_files.append(resize_output)

                urls.append(
                    f"file 'video_{video.ID}_resize.{ext}'"
                )

                db.InsertLogs(
                    projectId,
                    0,
                    "mergingvideos",
                    f"resizing video={video.ID}",
                    "end"
                )

            concat_file = os.path.join(
                filePath,
                f"inputUrls{projectId}.txt"
            )

            with open(concat_file, "w") as f:
                for line in urls:
                    f.write(line + "\n")

            output_file = os.path.join(
                filePath,
                f"MergeVideo_{projectId}.{ext}"
            )

            result = subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    concat_file,

                    "-c",
                    "copy",

                    output_file
                ],
                cwd=filePath,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True
            )

            db.InsertLogs(
                projectId,
                0,
                "mergingvideos",
                f"concat output: {result.stdout}",
                "info"
            )

            if not os.path.exists(output_file):
                raise Exception("Merged resize video not generated")

            videoUrl = GCSMergeVideoUpload(
                projectId,
                0,
                mergerVidFileName,
                ext
            )

        # =====================================================
        # DB UPDATE
        # =====================================================
        if primaryVideoMerging != 1:

            db.UpdatePrimaryVideoMergingUrl(
                primaryVideoId,
                videoUrl,
                mergerVidFileName
            )

            UpdateMergeVideos(
                projectId,
                primaryVideoId,
                cameraAngle,
                True
            )

        else:

            insertedId = db.AddMergeVideo(
                projectId,
                videoUrl,
                mergerVidFileName,
                cameraAngle
            )

            UpdateMergeVideos(
                projectId,
                insertedId,
                cameraAngle,
                False
            )

        db.InsertLogs(
            projectId,
            0,
            "mergingvideos",
            "MergeVideos",
            "end"
        )

    except Exception as e:

        db.InsertLogs(
            projectId,
            0,
            "mergingvideos",
            f"exception={str(e)}",
            "exception"
        )

        db.InsertLogs(
            projectId,
            0,
            "mergingvideos",
            traceback.format_exc(),
            "exception"
        )

        SendMergeEmail(
            projectId,
            0,
            f"Merging Videos Exception: {str(e)}"
        )

        raise

    finally:

        remove_merge_video_dirs(projectId, 0)


# =========================================================
# GCS UPLOAD
# =========================================================
def GCSMergeVideoUpload(projectID, videoID, uploadFileName, ext):

    db.InsertLogs(
        projectID,
        videoID,
        "mergingvideos",
        "GCSUpload",
        "start"
    )

    bucket = storage_client.bucket(cfg.GCS_BUCKET_NAME)

    object_name = (
        f"{cfg.GCS_DIRECTORY}/"
        f"{projectID}/"
        f"{uploadFileName}.{ext}"
    )

    blob = bucket.blob(object_name)

    filePath = os.path.join(
        str(pathlib.Path(__file__).parent),
        f"MergeVideos_{projectID}"
    )

    local_file = os.path.join(
        filePath,
        f"MergeVideo_{projectID}.{ext}"
    )

    blob.upload_from_filename(
        local_file,
        content_type=f"video/{ext}"
    )

    url = (
        f"https://storage.googleapis.com/"
        f"{cfg.GCS_BUCKET_NAME}/"
        f"{object_name}"
    )

    db.InsertLogs(
        projectID,
        videoID,
        "mergingvideos",
        "GCSUpload",
        "end"
    )

    return url


# =========================================================
# UPDATE MERGE API
# =========================================================
def UpdateMergeVideos(
    projectId,
    videoId,
    cameraAngle,
    isAdditionalMerged
):

    db.InsertLogs(
        projectId,
        videoId,
        "mergingvideos",
        "update merging videos api",
        "start"
    )

    parameters = {
        "projectId": projectId,
        "videoId": videoId,
        "cameraAngle": cameraAngle,
        "isAdditionalMerged": isAdditionalMerged
    }

    requests.get(
        url=cfg.ApiUrl + "/Project/UpdateMergeVideos",
        params=parameters
    )

    db.InsertLogs(
        projectId,
        videoId,
        "mergingvideos",
        "update merging videos api",
        "end"
    )

    return "success"


# =========================================================
# SEND ERROR EMAIL
# =========================================================
def SendMergeEmail(projectId, videoId, exception):

    db.InsertLogs(
        projectId,
        videoId,
        "mergingvideos",
        "SendExceptionEmail",
        "start"
    )

    authtoken = db.GetSysteParamValue("AuthToken")

    parameters = {
        "projectid": projectId,
        "exceptionMessage": exception,
        "authToken": authtoken,
        "subject": "Merge Videos Exception"
    }

    requests.get(
        url=cfg.ApiUrl + "/Project/SendEmail",
        params=parameters
    )

    db.InsertLogs(
        projectId,
        videoId,
        "mergingvideos",
        "SendExceptionEmail",
        "end"
    )

    return "success"


# =========================================================
# CREATE TEMP DIR
# =========================================================
def make_merge_video_dirs(projectId, videoId):

    db.InsertLogs(
        projectId,
        videoId,
        "mergingvideos",
        "making directory",
        "start"
    )

    path = os.path.join(
        str(pathlib.Path(__file__).parent),
        f"MergeVideos_{projectId}"
    )

    os.makedirs(path, exist_ok=True)

    db.InsertLogs(
        projectId,
        videoId,
        "mergingvideos",
        "making directory",
        "end"
    )


# =========================================================
# REMOVE TEMP DIR
# =========================================================
def remove_merge_video_dirs(projectId, videoId):

    db.InsertLogs(
        projectId,
        videoId,
        "mergingvideos",
        "removing directory",
        "start"
    )

    path = os.path.join(
        str(pathlib.Path(__file__).parent),
        f"MergeVideos_{projectId}"
    )

    if os.path.exists(path):
        shutil.rmtree(path)

    db.InsertLogs(
        projectId,
        videoId,
        "mergingvideos",
        "removing directory",
        "end"
    )
import os
import json
import requests
import logging
import subprocess

from handlers.thumbnails import process_thumbnail
from handlers.optimizevideo import process_optimize_video
from handlers.cliprender import process_iclip_render
from handlers.saveandcoach import prrocess_mergeclips
from handlers.mergevideos import process_mergevideos
from handlers.rendervideo import render_video
def main(): 
    try:
        payload = os.environ.get("JOB_PAYLOAD") 
        if not payload:
            raise Exception("JOB_PAYLOAD not provided") 
        params = json.loads(payload)
        job_type = params.get("type") 
        logging.info(f"Render Job Started: {job_type}") 
        if job_type == "generate_thumbnail":
            process_thumbnail(params)
        elif job_type =="optimize_video":
            process_optimize_video(params)
        elif job_type == "render_clip":
            process_iclip_render(params)   
        elif job_type == "final_clip_render":
            prrocess_mergeclips(params)   
        elif job_type == "render_video":
            render_video(params)   
        elif job_type == "merge_videos":
            process_mergevideos(params)   
        else:
            raise Exception(f"Unknown job type: {job_type}")

        logging.info("Render Job Completed Successfully")

    except Exception as e:
        logging.exception("Render Job Failed")
        raise


if __name__ == "__main__":
    main()
import os
import json
import logging
import subprocess

from handlers.aieventdetect import process_ai_event_detect


def main():
    try:
        payload = os.environ.get("JOB_PAYLOAD")

        if not payload:
            raise Exception("JOB_PAYLOAD not provided")

        params = json.loads(payload)
        job_type = params.get("type")

        logging.info(f"AI Job Started: {job_type}")

        if job_type == "ai_event_detect":
            process_ai_event_detect(params)

        else:
            raise Exception(f"Unknown job type: {job_type}")

        logging.info("AI Job Completed Successfully")

    except Exception as e:
        logging.exception("AI Job Failed")
        raise


if __name__ == "__main__":
    main()
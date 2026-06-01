/api
  app.py
  pubsub_client.py
  Dockerfile
 

/worker
  /common
    - __init__.py
    - config.py
    - dbintegration.py 
  /render
    /handlers 
     - thumbnails.py
    main.py
    Dockerfile
    requirements.txt 
  /ai  
    /handlers
     - aieventdetect.py 
    main.py
    Dockerfile
    requirements.txt


  -------------------------------
  
gcloud run deploy videoai-api-staging --source . --region us-central1
gcloud run jobs deploy video-render-job-staging --source ./worker/render --region us-central1 --tasks 1 --memory 4Gi --cpu 2 --task-timeout 3600s --max-retries 3 --set-env-vars PYTHONPATH=/app
gcloud run jobs update video-render-job-staging --region us-central1 --vpc-connector sports-jobs-connector --vpc-egress all-traffic
gcloud run jobs deploy video-ai-job-staging --source ./worker/ai --region us-central1 --tasks 1 --memory 4Gi --cpu 2 --task-timeout 10000 --max-retries 3 --set-env-vars PYTHONPATH=/app
gcloud run jobs update video-ai-job-staging --region us-central1 --vpc-connector sports-jobs-connector --vpc-egress all-traffic
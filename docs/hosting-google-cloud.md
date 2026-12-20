# Hosting on Google Cloud (advanced)

[← Back to the start page](../README.md)

You don't need any of this to use Voice Tutor on your own computer. It is for running your copy as a **private website**, so that you can use it from a phone or another computer. It takes an hour or so the first time, a Google Cloud account with billing switched on, and some comfort with typing commands.

The app runs on Google Cloud Run. Google's Identity-Aware Proxy (IAP) asks for a Google sign-in before anything reaches the app, and lets in only the accounts you grant. The app itself has no logins.

- **Code:** built from `Dockerfile`. `.gcloudignore` uploads only `Dockerfile`, `requirements.txt`, `tutor/` and `web/`, never `.env`, `data/` or study files. Inside the container the app runs as an ordinary user (number 10001), not as root: it can read its code and write only to `/data`.
- **Data:** the subject folders live in a private Cloud Storage bucket (`<project>-data`), mounted at `/data` as belonging to that user (`deploy.ps1` sets this on every deploy). If the app finds it can't write there, it refuses to start and says so in its log; Cloud Run then keeps serving the version that was already running.
- **Keys:** `ANTHROPIC_API_KEY` and `ELEVENLABS_API_KEY` come from Secret Manager (`anthropic-api-key`, `elevenlabs-api-key`). `deploy.ps1` fails until both secrets exist. The hosted app's keys can't be changed from its Settings: change the secret and deploy again. (This guide and `deploy.ps1` set the hosted copy up for Claude. Another provider there would mean adding the `TUTOR_PROVIDER` and `TUTOR_OTHER_…` settings to the deploy yourself; that hasn't been tried.)
- **Server:** one instance at most, since sessions live in memory and it's the only writer of the data files. Sessions are also saved to the bucket after every turn, so one carries on after Cloud Run stops an idle server.
- **Time zone:** the clock the study plan uses for "today". `deploy.ps1` passes this computer's time zone, or the one you name (below).
- **Logs:** each thing the server reports is one entry in Cloud Logging with its severity, and an unexpected error carries the place in the code it came from. The app's own messages leave out what you said and what is in your files. Read the latest with `gcloud run services logs read ai-tutor --project $P --region us-central1 --limit 50`.
- **Sign-in expiry:** when the IAP sign-in expires, the page opens a small window to renew it and retries the request.

## What you need

- The [gcloud CLI](https://cloud.google.com/sdk/docs/install), signed in to the Google account that will own the project: `gcloud auth login`.
- PowerShell. It comes with Windows; on a Mac, install [PowerShell 7](https://learn.microsoft.com/powershell/scripting/install/installing-powershell-on-macos) and run the commands below in `pwsh`.
- The app already working on your computer, with its keys in `.env`.

## One-time setup

Pick a project ID (lowercase letters, digits and dashes, unique across Google Cloud, such as `my-tutor-1234`) and run these in the app's folder:

```powershell
$P = "my-tutor-1234"          # your project ID
$SA = "tutor-runtime@$P.iam.gserviceaccount.com"

gcloud projects create $P --name "Voice Tutor"
gcloud billing projects link $P --billing-account <billing-account-id>   # gcloud billing accounts list shows yours
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com `
  secretmanager.googleapis.com iap.googleapis.com storage.googleapis.com `
  cloudresourcemanager.googleapis.com --project $P

# The data bucket: private, and nothing in it can be made public.
gcloud storage buckets create "gs://$P-data" --location us-central1 --uniform-bucket-level-access `
  --public-access-prevention --project $P
# Optional: start the website with the subjects already on this computer.
gcloud storage cp -r data/subjects "gs://$P-data/"

# The account the app runs as, allowed to read the two keys and to use the bucket.
gcloud iam service-accounts create tutor-runtime --project $P
gcloud storage buckets add-iam-policy-binding "gs://$P-data" --member "serviceAccount:$SA" --role roles/storage.objectUser

# The two keys, piped from .env so the values are never printed.
foreach ($pair in @(@("ANTHROPIC_API_KEY", "anthropic-api-key"), @("ELEVENLABS_API_KEY", "elevenlabs-api-key"))) {
  (Select-String -Path .env -Pattern "^$($pair[0])=(.+)$").Matches[0].Groups[1].Value |
    gcloud secrets create $pair[1] --data-file=- --project $P
  gcloud secrets add-iam-policy-binding $pair[1] --project $P --member "serviceAccount:$SA" `
    --role roles/secretmanager.secretAccessor
}
```

(After changing a key later: the same pipe into `gcloud secrets versions add <secret-name> --data-file=- --project $P`, then deploy again.)

Tell the deploy script which project is yours, by adding these lines to `.env`:

```
TUTOR_DEPLOY_PROJECT=my-tutor-1234
# Optional. Left out: this computer's time zone, and us-central1.
TUTOR_DEPLOY_TZ=America/Chicago
TUTOR_DEPLOY_REGION=us-central1
```

Then deploy for the first time:

```powershell
.\deploy.ps1 -NoIap   # private, but nobody can open it until the sign-in below is set up
```

A project with no organization (a personal Google account's) can't have Google's sign-in made for it from the command line, so that part is done once in the [Cloud Console](https://console.cloud.google.com/):

1. **Google Auth Platform > Get started:** app name, your email as support and contact address, audience **External**. Then, under **Audience**, add your Gmail as a test user (only test users can sign in while the app is in Testing).
2. **Clients > Create client:** type **Web application**. Keep the dialog open: its secret is shown only once. Give IAP the client ID and secret with `gcloud beta iap settings set <file> --project $P --resource-type cloud-run --service ai-tutor --region us-central1`, where the file holds `{"accessSettings":{"oauthSettings":{"clientId":"…","clientSecret":"…"}}}`. Delete the file afterwards.
3. Edit the client and add the redirect URI `https://iap.googleapis.com/v1/oauth/clientIds/<client-id>:handleRedirect`.
4. **Cloud Run > ai-tutor > Security:** tick **Identity Aware Proxy (IAP)** and redeploy. From then on, `.\deploy.ps1` keeps IAP on.
5. Let yourself in:

   ```powershell
   gcloud beta iap web add-iam-policy-binding --member user:<your Google account's email> --role roles/iap.httpsResourceAccessor `
     --region us-central1 --resource-type cloud-run --service ai-tutor --project $P
   ```

The deploy prints the site's address (`https://ai-tutor-<number>.us-central1.run.app`). On a phone, open it and add it to the home screen.

## After a code change

`.\deploy.ps1`. It runs the offline tests first and doesn't deploy if one fails; `.\deploy.ps1 -SkipTests` deploys regardless, and `.\deploy.ps1 -DryRun` only shows the command it would run.

## Backups

The bucket holds the only copy of your tracker, plan and transcripts. Turn on object versioning once, so an overwritten or deleted file can be brought back, and let old versions expire after 30 days so they don't pile up:

```powershell
gcloud storage buckets update "gs://$P-data" --versioning --project $P
'{"rule":[{"action":{"type":"Delete"},"condition":{"daysSinceNoncurrentTime":30}}]}' | Set-Content lifecycle.json
gcloud storage buckets update "gs://$P-data" --lifecycle-file lifecycle.json --project $P
```

## Good to know

- **Cost** for one person is a few dollars a month or less: Cloud Run bills while a request is open or the server is running, and stops about 15 minutes after the last one. Claude and ElevenLabs usage is billed by those services as before.
- **Uploads** are limited to 32 MB per request on Cloud Run (the app says so if one is refused for its size). Copy bigger PDFs into the bucket with `gcloud storage cp` and add them from the app's folder with the command line instead (see [Using Voice Tutor](using-it.md)).
- **A custom domain** doesn't work with this setup: Cloud Run's free domain mapping can't get its HTTPS certificate while IAP is on, because IAP intercepts Google's ownership check. The supported route is an external HTTPS load balancer with IAP on its backend (about $18 a month). For one person the run.app address is fine.
- **Two copies of your data.** Once the website is in use, it holds the real data: the `data/` folder on your computer is a separate copy and doesn't sync.
- **Privacy.** Google Cloud (Cloud Run, the data bucket, logs, Secret Manager) doesn't train on customer data without permission.

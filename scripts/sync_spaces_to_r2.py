"""One-way sync: DigitalOcean Spaces -> Cloudflare R2 (media migration).

Copies every object that is missing in R2, or whose size/ETag differs, from
the Spaces bucket into the R2 bucket. NEVER deletes anything on either side,
so it is safe to re-run as often as needed (e.g. once before the cutover and
once right after, to catch uploads made in between).

Credentials come from environment variables only (nothing is hard-coded):

    SPACES_KEY, SPACES_SECRET          read access to the Spaces bucket
    SPACES_BUCKET   (default legacy-link-production-media)
    SPACES_ENDPOINT (default https://fra1.digitaloceanspaces.com)
    R2_KEY, R2_SECRET                  read/write access to the R2 bucket
    R2_BUCKET       (default legacylinkafrica)
    R2_ENDPOINT                        https://<account-id>.r2.cloudflarestorage.com

Usage:
    python scripts/sync_spaces_to_r2.py --inventory   # Spaces only: count + size
    python scripts/sync_spaces_to_r2.py               # dry run: show what would copy
    python scripts/sync_spaces_to_r2.py --apply       # copy, then verify
"""
import argparse
import os
import sys
from collections import Counter

import boto3
from botocore.config import Config


def client(endpoint, key, secret, region):
    return boto3.client(
        's3', endpoint_url=endpoint, aws_access_key_id=key,
        aws_secret_access_key=secret, region_name=region,
        config=Config(retries={'max_attempts': 5, 'mode': 'standard'}),
    )


def listing(s3, bucket):
    """Return {key: (size, etag)} for every object in the bucket."""
    out = {}
    for page in s3.get_paginator('list_objects_v2').paginate(Bucket=bucket):
        for o in page.get('Contents', []):
            out[o['Key']] = (o['Size'], o['ETag'].strip('"'))
    return out


def human(n):
    for unit in ('B', 'KB', 'MB', 'GB'):
        if n < 1024:
            return f'{n:.1f} {unit}'
        n /= 1024
    return f'{n:.1f} TB'


def diff(src, dst):
    """Keys to copy: missing in dst, or size differs, or (non-multipart) ETag differs."""
    todo = []
    for k, (size, etag) in src.items():
        if k not in dst:
            todo.append((k, 'missing'))
        elif dst[k][0] != size:
            todo.append((k, 'size differs'))
        elif '-' not in etag and '-' not in dst[k][1] and etag != dst[k][1]:
            todo.append((k, 'content differs'))
    return todo


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--inventory', action='store_true', help='only summarise the Spaces bucket')
    ap.add_argument('--apply', action='store_true', help='actually copy (default is dry run)')
    args = ap.parse_args()
    env = os.environ.get

    spaces_bucket = env('SPACES_BUCKET', 'legacy-link-production-media')
    spaces = client(env('SPACES_ENDPOINT', 'https://fra1.digitaloceanspaces.com'),
                    env('SPACES_KEY'), env('SPACES_SECRET'), 'fra1')
    src = listing(spaces, spaces_bucket)
    prefixes = Counter(k.split('/')[0] + '/' if '/' in k else '(root)' for k in src)
    print(f'Spaces {spaces_bucket}: {len(src)} objects, {human(sum(s for s, _ in src.values()))}')
    for p, n in prefixes.most_common():
        print(f'  {p:<30} {n}')
    if args.inventory:
        return

    r2_bucket = env('R2_BUCKET', 'legacylinkafrica')
    r2 = client(env('R2_ENDPOINT'), env('R2_KEY'), env('R2_SECRET'), 'auto')
    dst = listing(r2, r2_bucket)
    only_r2 = [k for k in dst if k not in src]
    print(f'R2 {r2_bucket}: {len(dst)} objects, {human(sum(s for s, _ in dst.values()))} '
          f'({len(only_r2)} exist only in R2 - left untouched)')

    todo = diff(src, dst)
    print(f'To copy: {len(todo)} objects, {human(sum(src[k][0] for k, _ in todo))}')
    for k, why in todo[:20]:
        print(f'  {why:<16} {k}')
    if len(todo) > 20:
        print(f'  ... and {len(todo) - 20} more')
    if not args.apply or not todo:
        if not args.apply:
            print('Dry run - nothing copied. Re-run with --apply to copy.')
        return

    failed = []
    for i, (k, _) in enumerate(todo, 1):
        try:
            obj = spaces.get_object(Bucket=spaces_bucket, Key=k)
            extra = {'ContentType': obj.get('ContentType', 'application/octet-stream')}
            for h in ('CacheControl', 'ContentDisposition', 'ContentEncoding'):
                if obj.get(h):
                    extra[h] = obj[h]
            r2.upload_fileobj(obj['Body'], r2_bucket, k, ExtraArgs=extra)
        except Exception as e:  # keep going; report at the end
            failed.append((k, str(e)[:120]))
        if i % 50 == 0 or i == len(todo):
            print(f'  copied {i - len(failed)}/{len(todo)}')

    # Verify: every Spaces object must now exist in R2 with the same size.
    dst = listing(r2, r2_bucket)
    bad = [k for k, (size, _) in src.items() if k not in dst or dst[k][0] != size]
    print(f'Verify: {len(src) - len(bad)}/{len(src)} Spaces objects present in R2 with matching size')
    for k, err in failed:
        print(f'  FAILED {k}: {err}')
    for k in bad[:20]:
        print(f'  MISMATCH {k}')
    sys.exit(1 if bad or failed else 0)


if __name__ == '__main__':
    main()

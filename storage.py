"""Where FileBox keeps its data: your laptop (local) or AWS (DynamoDB + S3)."""
import json
import os
import sqlite3
import time
from pathlib import Path
from urllib.parse import quote


class LocalStore:
    """For trying FileBox on one computer. Data goes in the local_data folder."""

    def __init__(self, root):
        self.root = Path(root)
        (self.root / "files").mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS items (kind TEXT, pk TEXT, sk TEXT, data TEXT, PRIMARY KEY (kind, pk, sk))")

    def _db(self):
        return sqlite3.connect(self.root / "filebox.db", timeout=10)

    def _get(self, kind, pk, sk=""):
        with self._db() as db:
            row = db.execute("SELECT data FROM items WHERE kind=? AND pk=? AND sk=?", (kind, pk, sk)).fetchone()
        return json.loads(row[0]) if row else None

    def _put(self, kind, pk, sk, item, verb="INSERT OR REPLACE"):
        with self._db() as db:
            db.execute(f"{verb} INTO items VALUES (?,?,?,?)", (kind, pk, sk, json.dumps(item)))

    def _delete(self, kind, pk, sk=""):
        with self._db() as db:
            db.execute("DELETE FROM items WHERE kind=? AND pk=? AND sk=?", (kind, pk, sk))

    def create_user(self, user):
        try:
            self._put("user", user["userId"], "", user, verb="INSERT")
            return True
        except sqlite3.IntegrityError:
            return False

    def get_user(self, uid):
        return self._get("user", uid)

    def put_session(self, session):
        self._put("session", session["sessionId"], "", session)

    def get_session(self, sid):
        return self._get("session", sid)

    def delete_session(self, sid):
        self._delete("session", sid)

    def put_doc(self, doc):
        self._put("doc", doc["userId"], doc["documentId"], doc)

    def get_doc(self, uid, doc_id):
        return self._get("doc", uid, doc_id)

    def list_docs(self, uid):
        with self._db() as db:
            rows = db.execute("SELECT data FROM items WHERE kind='doc' AND pk=?", (uid,)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def delete_doc(self, uid, doc_id):
        self._delete("doc", uid, doc_id)

    def bump(self, name):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT data FROM items WHERE kind='stats' AND pk='STATS'").fetchone()
            stats = json.loads(row[0]) if row else {}
            stats[name] = stats.get(name, 0) + 1
            db.execute("INSERT OR REPLACE INTO items VALUES ('stats','STATS','',?)", (json.dumps(stats),))

    def stats(self):
        return self._get("stats", "STATS") or {}

    def path(self, key):
        return self.root / "files" / key  # keys are built by the server, never by the user

    def upload_target(self, doc, max_bytes):
        return {"url": f"/local-upload/{doc['documentId']}", "fields": {}}

    def file_size(self, key):
        path = self.path(key)
        return path.stat().st_size if path.is_file() else None

    def delete_file(self, key):
        self.path(key).unlink(missing_ok=True)


class AwsStore:
    def __init__(self, region, bucket):
        import boto3
        from botocore.config import Config

        ddb = boto3.resource("dynamodb", region_name=region)
        self.users = ddb.Table(os.getenv("USERS_TABLE", "FileBoxUsers"))
        self.docs = ddb.Table(os.getenv("DOCS_TABLE", "FileBoxDocuments"))
        self.sessions = ddb.Table(os.getenv("SESSIONS_TABLE", "FileBoxSessions"))
        # Use the Region's own S3 address, so browser uploads are not redirected.
        self.s3 = boto3.client("s3", region_name=region, endpoint_url=f"https://s3.{region}.amazonaws.com",
                               config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}))
        self.bucket = bucket

    def create_user(self, user):
        from botocore.exceptions import ClientError
        try:
            self.users.put_item(Item=user, ConditionExpression="attribute_not_exists(userId)")
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
                return False
            raise

    def get_user(self, uid):
        return self.users.get_item(Key={"userId": uid}).get("Item")

    def put_session(self, session):
        self.sessions.put_item(Item=session)

    def get_session(self, sid):
        return self.sessions.get_item(Key={"sessionId": sid}, ConsistentRead=True).get("Item")

    def delete_session(self, sid):
        self.sessions.delete_item(Key={"sessionId": sid})

    def put_doc(self, doc):
        self.docs.put_item(Item=doc)

    def get_doc(self, uid, doc_id):
        return self.docs.get_item(Key={"userId": uid, "documentId": doc_id}, ConsistentRead=True).get("Item")

    def list_docs(self, uid):
        from boto3.dynamodb.conditions import Key
        args = {"KeyConditionExpression": Key("userId").eq(uid), "ConsistentRead": True}
        items = []
        while True:
            page = self.docs.query(**args)
            items += page["Items"]
            if "LastEvaluatedKey" not in page:
                return items
            args["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    def delete_doc(self, uid, doc_id):
        self.docs.delete_item(Key={"userId": uid, "documentId": doc_id})

    def bump(self, name):
        self.users.update_item(Key={"userId": "STATS"}, UpdateExpression="ADD #n :one",
                               ExpressionAttributeNames={"#n": name}, ExpressionAttributeValues={":one": 1})

    def stats(self):
        return self.users.get_item(Key={"userId": "STATS"}).get("Item") or {}

    def upload_target(self, doc, max_bytes):
        # The browser sends the file straight to S3, so big files never pass through EC2.
        return self.s3.generate_presigned_post(
            self.bucket, doc["s3Key"],
            Conditions=[["content-length-range", 0, max_bytes]], ExpiresIn=900)

    def file_size(self, key):
        from botocore.exceptions import ClientError
        try:
            return self.s3.head_object(Bucket=self.bucket, Key=key)["ContentLength"]
        except ClientError:
            return None

    def download_url(self, doc):
        return self.s3.generate_presigned_url("get_object", ExpiresIn=300, Params={
            "Bucket": self.bucket, "Key": doc["s3Key"],
            "ResponseContentType": "application/octet-stream",
            "ResponseContentDisposition": "attachment; filename*=UTF-8''" + quote(doc["fileName"], safe="")})

    def delete_file(self, key):
        self.s3.delete_object(Bucket=self.bucket, Key=key)

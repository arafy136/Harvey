import json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from app.db import database
from app.db.schema import initialize_database
from app.services.auth_service import create_initial_admin, create_user, authenticate_user
from app.services import os_action_service as service
from scripts.harvey_desktop import start_backend

class SavedPermissionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.old=database.DATABASE_PATH
        database.DATABASE_PATH=Path(self.temp.name)/'test.db'
        self.root=Path(self.temp.name)
        self.root_patch=patch.object(service,'DOCUMENTS_ROOT',self.root)
        self.root_patch.start()
        (self.root/'file.txt').write_text('example')
        initialize_database()
        self.admin=create_initial_admin('admin@example.test','test password for administrator')
        self.operator=create_user('operator@example.test','test password for operator')
    def tearDown(self):
        self.root_patch.stop(); database.DATABASE_PATH=self.old; self.temp.cleanup()
    def test_grants_are_per_user_scoped_and_revocable(self):
        action=service.request_folder_listing('',self.admin.id)
        self.assertEqual(service.resolve_action(action['id'],self.admin.id,True,require_grant=True)['status'],'pending')
        service.set_grant(self.admin.id,'list_folder',True)
        self.assertTrue(service.get_grants(self.admin.id)['list_folder'])
        self.assertFalse(service.get_grants(self.operator.id)['list_folder'])
        self.assertEqual(service.resolve_action(action['id'],self.admin.id,True,require_grant=True)['status'],'completed')
        another=service.request_open_app('notepad',self.admin.id)
        self.assertEqual(service.resolve_action(another['id'],self.admin.id,True,require_grant=True)['status'],'pending')
        service.set_grant(self.admin.id,'list_folder',False)
        next_action=service.request_folder_listing('',self.admin.id)
        self.assertEqual(service.resolve_action(next_action['id'],self.admin.id,True,require_grant=True)['status'],'pending')
        conn=database.get_connection()
        try:
            events=[r[0] for r in conn.execute('SELECT event_type FROM os_action_grant_events ORDER BY id')]
            self.assertEqual(events,['granted','revoked'])
        finally:
            conn.close()
    def test_operator_and_other_user_cannot_gain_grant(self):
        with self.assertRaises(service.OSActionError): service.set_grant(self.operator.id,'list_folder',True)
        with self.assertRaises(service.OSActionError): service.set_grant(self.admin.id,'shell',True)
        service.set_grant(self.admin.id,'list_folder',True)
        action=service.request_folder_listing('',self.operator.id)
        self.assertEqual(service.resolve_action(action['id'],self.admin.id,True,require_grant=True)['status'],'pending')
    def test_http_grants_require_admin_and_auto_run_only_own_actions(self):
        admin=authenticate_user('admin@example.test','test password for administrator').token
        operator=authenticate_user('operator@example.test','test password for operator').token
        server,thread,listener,port=start_backend()
        def call(path,method,token,data=None):
            req=Request(f'http://127.0.0.1:{port}/api/os-actions'+path,method=method,data=json.dumps(data).encode() if data is not None else None,headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
            return urlopen(req,timeout=6)
        try:
            with self.assertRaises(HTTPError) as err: call('/permissions/list_folder','PUT',operator,{'enabled':True})
            self.assertEqual(err.exception.code,403); err.exception.close()
            with call('/permissions/list_folder','PUT',admin,{'enabled':True}) as response: self.assertTrue(json.load(response)['list_folder'])
            with call('','POST',admin,{'kind':'list_folder','relative_path':''}) as response: self.assertEqual(json.load(response)['status'],'completed')
            with call('','POST',operator,{'kind':'list_folder','relative_path':''}) as response: self.assertEqual(json.load(response)['status'],'pending')
            with call('/permissions/list_folder','PUT',admin,{'enabled':False}) as response: self.assertFalse(json.load(response)['list_folder'])
            with call('','POST',admin,{'kind':'list_folder','relative_path':''}) as response: self.assertEqual(json.load(response)['status'],'pending')
        finally:
            server.should_exit=True; thread.join(timeout=5); listener.close()

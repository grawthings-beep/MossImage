import base64
import json
import io
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launch import credentials
from pod_boot import progress_server, run_setup
import pod_jupyter
from studio.assets import PINS


class BootTests(unittest.TestCase):
    def test_jupyter_installs_in_separate_environment_on_plain_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            env_dir = workspace / 'jupyter-venv'
            process = Mock()
            with patch.dict('os.environ', {'MOSS_PASSWORD': 'test-login'}), \
                 patch.object(pod_jupyter, 'listening', return_value=False), \
                 patch.object(pod_jupyter.shutil, 'which', return_value=None), \
                 patch.object(pod_jupyter.importlib.util, 'find_spec', return_value=None), \
                 patch.object(pod_jupyter.subprocess, 'run') as run, \
                 patch.object(pod_jupyter, 'start_lab', return_value=process) as start:
                pod_jupyter.prepare(workspace, env_dir, '10.0.0.3')
            self.assertEqual(run.call_args_list[0].args[0], [sys.executable, '-m', 'venv', str(env_dir)])
            install = run.call_args_list[1].args[0]
            self.assertEqual(install[-2:], ['install', pod_jupyter.LAB_PACKAGE])
            self.assertEqual(start.call_args.args[0], [install[0], '-m', 'jupyterlab'])
            self.assertEqual(start.call_args.args[1:5], (workspace, '0.0.0.0', '10.0.0.3', 8888))
            self.assertEqual(start.call_args.args[5]['JUPYTER_TOKEN'], 'test-login')

    def test_jupyter_reuses_existing_lab_on_proxy_interface(self):
        with patch.object(pod_jupyter, 'listening', return_value=True), \
             patch.object(pod_jupyter, 'lab_ready', return_value=True) as ready, \
             patch.object(pod_jupyter, 'start_lab') as start:
            pod_jupyter.prepare(Path('workspace'), Path('venv'), '10.0.0.3')
        ready.assert_called_once_with('10.0.0.3', 8888)
        start.assert_not_called()

    def test_jupyter_accepts_the_current_pods_proxy_origin(self):
        process = Mock()
        process.poll.return_value = None
        with patch.object(pod_jupyter.subprocess, 'Popen', return_value=process) as spawn, \
             patch.object(pod_jupyter, 'lab_ready', return_value=True):
            pod_jupyter.start_lab(['jupyter-lab'], Path('/workspace'), '0.0.0.0', '10.0.0.3', 8888,
                                  {'RUNPOD_POD_ID': 'pod123'}, Mock())
        self.assertIn('--ServerApp.allow_origin=https://pod123-8888.proxy.runpod.net', spawn.call_args.args[0])
        self.assertIn('--IdentityProvider.cookie_name=moss-jupyter-login', spawn.call_args.args[0])

    def test_preparation_failure_reaches_status_without_secret_or_signed_url(self):
        process = Mock()
        process.stdout = io.StringIO('MOSS_STAGE=Checking download\nMOSS_ERROR=HTTP 401 token=test-secret https://example.invalid/?signed=private\n')
        process.wait.return_value = 1
        process.poll.return_value = 1
        status = {'error': 'old failure'}
        with patch('pod_boot.subprocess.Popen', return_value=process), \
             patch.dict('os.environ', {'CIVITAI_TOKEN': 'test-secret'}):
            self.assertEqual(run_setup(status), 1)
        self.assertIn('HTTP 401', status['error'])
        self.assertNotIn('test-secret', status['error'])
        self.assertNotIn('signed=private', status['error'])
        self.assertEqual(status['message'], 'Checking download')

    def test_configured_password_used_without_overwriting_saved_login(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'login.json'
            with patch.dict('os.environ', {'MOSS_PASSWORD': ''}):
                original = credentials(path)
            with patch.dict('os.environ', {'MOSS_PASSWORD': 'chosen-test-password'}):
                self.assertEqual(credentials(path), {'username': 'moss', 'password': 'chosen-test-password'})
                self.assertEqual(json.loads(path.read_text()), original)

    def test_startup_progress_requires_login_and_retry_requires_csrf(self):
        status = {'ready': False, 'failed': True, 'message': 'test failed', 'csrf': 'csrf-test'}
        retry = threading.Event()
        server = progress_server('127.0.0.1', 0, {'username': 'moss', 'password': 'test-password'}, status, retry)
        base = f'http://127.0.0.1:{server.server_address[1]}'
        auth = 'Basic '+base64.b64encode(b'moss:test-password').decode()
        try:
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(base+'/startup/status')
            self.assertEqual(error.exception.code, 401)
            error.exception.close()
            with urllib.request.urlopen(urllib.request.Request(base+'/startup/status', headers={'Authorization': auth})) as r:
                data = json.load(r)
                self.assertTrue(data['failed'])
                self.assertNotIn('test-password', json.dumps(data))
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(urllib.request.Request(base+'/startup/retry', data=b'', headers={'Authorization': auth}))
            self.assertEqual(error.exception.code, 403)
            error.exception.close()
            self.assertFalse(retry.is_set())
            with urllib.request.urlopen(urllib.request.Request(base+'/startup/retry', data=b'', headers={'Authorization': auth, 'X-Moss-Boot': data['csrf']})) as r:
                self.assertEqual(r.status, 202)
            self.assertTrue(retry.is_set())
        finally:
            server.shutdown()
            server.server_close()

    def test_character_workflows_refine_the_first_latent_and_save_both_passes(self):
        root = Path(__file__).resolve().parents[1]
        variants = [('08_Quality_Hires', [1152, 1536, 1], 'Quality'), ('10_Fast_Hires', [864, 1152, 1], 'Fast')]
        characters = [
            ('marciana_marine_study_30_v1', 'marciana_marine_study', 'm4rc14n4m4r1ne', 'Marciana'),
            ('marciana_marine_study_original_33', 'marciana_marine_study_original', 'm4rc14n4m4r1ne', 'Marciana/Original33'),
            ('marian_last_affection2_3k', 'marian_last_affection2_3k', 'm4r14nl4st2', 'Marian/LastAffection'),
        ]
        expected_files = {
            f'MOSS_{mode}_{slug}.json': (size, key, trigger, f'MOSS/{folder}/{quality}')
            for slug, key, trigger, folder in characters for mode, size, quality in variants
        }
        self.assertEqual({p.name for p in (root/'workflows').glob('*.json')}, set(expected_files))
        for filename, (size, key, trigger, prefix) in expected_files.items():
            with self.subTest(filename=filename):
                data = json.loads((root/'workflows'/filename).read_text(encoding='utf-8'))
                nodes = {n['id']: n for n in data['nodes']}
                self.assertEqual(nodes[1]['widgets_values'][0], PINS['cottonmoss']['file'])
                lora = PINS[key]
                self.assertEqual(nodes[10]['widgets_values'], [lora['file'], 1.0])
                self.assertEqual(sum(n['type'] == 'LoraLoaderModelOnly' for n in nodes.values()), 1)
                self.assertEqual(nodes[10]['properties']['models'], [{
                    'directory': 'loras', 'name': lora['file'],
                    'url': f"https://huggingface.co/{lora['repo']}/resolve/{lora['revision']}/{lora['file']}",
                }])
                self.assertIn(trigger, nodes[4]['widgets_values'][0])
                self.assertIn(trigger, nodes[15]['widgets_values'][0])
                self.assertEqual(nodes[6]['widgets_values'], size)
                self.assertEqual(nodes[7]['widgets_values'][2:6], [12, 3.0, 'er_sde', 'simple'])
                self.assertEqual(sum(n['type'] == 'KSampler' for n in nodes.values()), 2)
                self.assertEqual(nodes[19]['type'], 'LatentUpscaleBy')
                self.assertEqual(nodes[19]['widgets_values'], ['bislerp', 1.5])
                self.assertEqual(nodes[21]['type'], 'KSampler')
                self.assertEqual(nodes[21]['widgets_values'][2:], [8, 1.0, 'er_sde', 'simple', 0.55])
                self.assertEqual(nodes[22]['type'], 'VAEDecode')
                self.assertEqual(nodes[9]['widgets_values'], [prefix + '/base'])
                self.assertEqual(nodes[23]['widgets_values'], [prefix + '/final'])
                expected = {(7,0,8,0), (3,0,8,1), (8,0,9,0), (7,0,19,0),
                            (11,0,21,0), (4,0,21,1), (5,0,21,2), (19,0,21,3),
                            (21,0,22,0), (3,0,22,1), (22,0,23,0)}
                self.assertEqual({tuple(link[1:5]) for link in data['links']
                                  if link[3] in (8, 9, 19, 21, 22, 23)}, expected)

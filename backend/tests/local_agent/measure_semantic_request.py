"""Offline SDK wire-size comparison. Creates no provider request or budget entry."""
import ast
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/'backend'))
BASE='2af6a177977dc3119293b24645706a4a2a557f1c'


def source(path):
    return subprocess.check_output(['git','show',BASE+':'+path],cwd=ROOT).decode('utf-8')


def main():
    from agent_contracts import ACTIONS
    from agent_runtime import declarations,INSTRUCTION
    from google.genai import Client,types,_common
    from google.genai.models import _GenerateContentParameters_to_mldev
    tree=ast.parse(source('backend/agent_workflow.py'))
    nodes=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='declarations'
           or isinstance(n,ast.Assign) and any(isinstance(x,ast.Name) and x.id in ('FIELDS','NAMES') for x in n.targets)]
    ns={'ACTIONS':ACTIONS}
    exec(compile(ast.Module(body=nodes,type_ignores=[]),'<baseline-declarations>','exec'),ns)
    runtime=ast.parse(source('backend/agent_runtime.py'))
    instruction=next(ast.literal_eval(n.value) for n in runtime.body if isinstance(n,ast.Assign)
                     and any(isinstance(x,ast.Name) and x.id=='INSTRUCTION' for x in n.targets))
    current=declarations(initial=True)
    baseline=[x for x in current if not x['name'].startswith('prepare_')]+ns['declarations']()
    client=Client(api_key='synthetic-not-used')
    try:
        result={}
        for name,tools,prompt in [('before',baseline,instruction),('after',current,INSTRUCTION)]:
            params=types._GenerateContentParameters(model='gemini-3.1-flash-lite',
                contents=[{'role':'user','parts':[{'text':'Current date and time: 2026-12-01T12:00:00+00:00\n\nתזמין לי את הרכב למחר בין עשר לשתים עשרה בבוקר'}]}],
                config={'system_instruction':prompt,'tools':[{'function_declarations':tools}],
                        'automatic_function_calling':{'disable':True},'tool_config':{'function_calling_config':{'mode':'ANY'}}})
            wire=_GenerateContentParameters_to_mldev(client._api_client,params,None,params)
            text=json.dumps(_common.encode_unserializable_types(_common.convert_to_dict(wire)),ensure_ascii=False,separators=(',',':'))
            result[name]={'wire_utf8_bytes':len(text.encode('utf-8')),'declared_tools':len(tools)}
        print(json.dumps(result,sort_keys=True))
    finally:client.close()


if __name__=='__main__':main()

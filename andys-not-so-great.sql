--
-- PostgreSQL database dump
--

\restrict vfTt5lCX3ry90yecveptC79MhjL591QS16zEWF7lBI8oB7wtdbCdgbk8xKbuPec

-- Dumped from database version 18.6
-- Dumped by pg_dump version 18.6

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET transaction_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: root; Type: SCHEMA; Schema: -; Owner: root
--

CREATE SCHEMA root;


ALTER SCHEMA root OWNER TO root;

--
-- Name: sqlj; Type: SCHEMA; Schema: -; Owner: root
--

CREATE SCHEMA sqlj;


ALTER SCHEMA sqlj OWNER TO root;

--
-- Name: plpython3u; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS plpython3u WITH SCHEMA pg_catalog;


--
-- Name: EXTENSION plpython3u; Type: COMMENT; Schema: -; Owner: 
--

COMMENT ON EXTENSION plpython3u IS 'PL/Python3U untrusted procedural language';


--
-- Name: plsh; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS plsh WITH SCHEMA public;


--
-- Name: EXTENSION plsh; Type: COMMENT; Schema: -; Owner: 
--

COMMENT ON EXTENSION plsh IS 'PL/sh procedural language';


--
-- Name: vector; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;


--
-- Name: EXTENSION vector; Type: COMMENT; Schema: -; Owner: 
--

COMMENT ON EXTENSION vector IS 'vector data type and ivfflat and hnsw access methods';


--
-- Name: py_fetch_dataset_type; Type: TYPE; Schema: root; Owner: root
--

CREATE TYPE root.py_fetch_dataset_type AS (
	entry_id integer,
	text_id integer,
	text text
);


ALTER TYPE root.py_fetch_dataset_type OWNER TO root;

--
-- Name: _delete(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._delete(_file character varying) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
rm -vf "${1}"
$_$;


ALTER FUNCTION root._delete(_file character varying) OWNER TO root;

--
-- Name: _find(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._find(_path text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
find ${1}/* -type f
$_$;


ALTER FUNCTION root._find(_path text) OWNER TO root;

--
-- Name: _py_fetch_dataset(character varying, character varying, boolean); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._py_fetch_dataset(_path character varying, column_name character varying, _streaming boolean DEFAULT true) RETURNS SETOF root.py_fetch_dataset_type
    LANGUAGE plpython3u
    AS $$
from datasets import IterableDataset, Dataset, load_dataset
dataset:Dataset = load_dataset(path=_path, split="train", streaming=_streaming )
dataset_entry_id:int=1
for entry in dataset:
    row = entry[column_name]
    row_id:int=0
    if isinstance(row,list):
        for _row in row:
            yield (dataset_entry_id, row_id, _row)
            row_id+=1
    else: yield (dataset_entry_id, row_id, row)
    dataset_entry_id+=1
$$;


ALTER FUNCTION root._py_fetch_dataset(_path character varying, column_name character varying, _streaming boolean) OWNER TO root;

--
-- Name: _py_getec2instances(); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._py_getec2instances() RETURNS jsonb
    LANGUAGE plpython3u
    AS $$
import json
import boto3
instances = []
client = boto3.client('ec2', region_name='us-east-2')
instances = []
for reservation in client.describe_instances()['Reservations']:
    for instance in reservation['Instances']:
        id = instance['InstanceId']
        name = instance['Tags'][0]['Value']
        status = instance['State']['Name']
        status_code = instance['State']['Code']
        instances.append({"id": id, "name": name, "status": status, "status_code": status_code})
return json.dumps(instances)
$$;


ALTER FUNCTION root._py_getec2instances() OWNER TO root;

--
-- Name: _py_harmony_config(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._py_harmony_config(host_name character varying) RETURNS json
    LANGUAGE plpython3u
    AS $$
import harmony_hub
return harmony_hub.get_harmony_config(host_name)
$$;


ALTER FUNCTION root._py_harmony_config(host_name character varying) OWNER TO root;

--
-- Name: _py_harmony_send_command(character varying, character varying, character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._py_harmony_send_command(host character varying, device character varying, command character varying) RETURNS void
    LANGUAGE plpython3u
    AS $$
import harmony_hub
harmony_hub.send_command(host,device,command)
$$;


ALTER FUNCTION root._py_harmony_send_command(host character varying, device character varying, command character varying) OWNER TO root;

--
-- Name: _py_listfiles(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._py_listfiles(path character varying) RETURNS TABLE(text text)
    LANGUAGE plpython3u
    AS $$
from _functions import listFiles
return [path]
$$;


ALTER FUNCTION root._py_listfiles(path character varying) OWNER TO root;

--
-- Name: _py_println(text, text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._py_println(content text, filepath text) RETURNS void
    LANGUAGE plpython3u
    AS $$
print(content,file=open(filepath,'a'))
$$;


ALTER FUNCTION root._py_println(content text, filepath text) OWNER TO root;

--
-- Name: _py_readlines(character varying, integer); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._py_readlines(filepath character varying, batch_size integer DEFAULT 250000) RETURNS TABLE(text text)
    LANGUAGE plpython3u
    AS $$

loop_count:int=0
with open(filepath, 'r', encoding='utf-8') as file:
    batch:list[str]=[]
    for line in file:
        clean_line = line.strip()
        clean_line = None if len(clean_line) == 0 else clean_line
        batch.append(clean_line)
        if len(batch) == batch_size:
            yield batch
            batch.clear()

    if batch:
        yield batch
        batch.clear()

$$;


ALTER FUNCTION root._py_readlines(filepath character varying, batch_size integer) OWNER TO root;

--
-- Name: _py_rest_speaker_service_client(character varying, json); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._py_rest_speaker_service_client(_url character varying, _payload json) RETURNS void
    LANGUAGE plpython3u
    AS $$
class rest_speaker_service_client():
    def send(self,url:str, payload:dict):
        import requests
        requests.post(url, json=payload)
rest_speaker_service_client().send(url=_url, payload=_payload)
$$;


ALTER FUNCTION root._py_rest_speaker_service_client(_url character varying, _payload json) OWNER TO root;

--
-- Name: _py_tokenize(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._py_tokenize(_text text) RETURNS json
    LANGUAGE plpython3u
    AS $$
import os
import Pyro5.api
import json
standaloneTokenizer = Pyro5.api.Proxy("pyro:standalone-tokenizer@0.0.0.0:5433")
return json.dumps(standaloneTokenizer.tokenize(_text), indent=4)
$$;


ALTER FUNCTION root._py_tokenize(_text text) OWNER TO root;

--
-- Name: _python_version(); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._python_version() RETURNS text
    LANGUAGE plpython3u
    AS $$
    import sys
    return sys.version
$$;


ALTER FUNCTION root._python_version() OWNER TO root;

--
-- Name: _test(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._test(_text text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
/_bin/_pocket_tts "${1}"
$_$;


ALTER FUNCTION root._test(_text text) OWNER TO root;

--
-- Name: _tts(character varying, text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root._tts(_voice character varying, _text text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
/_bin/_pocket_tts "${1}" "${2}"
$_$;


ALTER FUNCTION root._tts(_voice character varying, _text text) OWNER TO root;

--
-- Name: bash_cmd(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.bash_cmd(_cmd text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
${1}
$_$;


ALTER FUNCTION root.bash_cmd(_cmd text) OWNER TO root;

--
-- Name: cat(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.cat(_path text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
cat "${1}"
$_$;


ALTER FUNCTION root.cat(_path text) OWNER TO root;

--
-- Name: cmd(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.cmd(_cmd text) RETURNS text
    LANGUAGE plpgsql
    AS $$
begin
    begin return root.bash_cmd(_cmd);
    exception
    when others then
        return null;
    end;
end;
$$;


ALTER FUNCTION root.cmd(_cmd text) OWNER TO root;

--
-- Name: cmd_to_table(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.cmd_to_table(_cmd text) RETURNS TABLE(content text)
    LANGUAGE plpgsql
    AS $$
declare
begin
    return query select regexp_split_to_table(root.cmd(_cmd), e'\n');
end;
$$;


ALTER FUNCTION root.cmd_to_table(_cmd text) OWNER TO root;

--
-- Name: curl(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.curl(_url text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
curl -s -L "${1}"
$_$;


ALTER FUNCTION root.curl(_url text) OWNER TO root;

--
-- Name: curl_html(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.curl_html(_url text) RETURNS text
    LANGUAGE plpgsql
    AS $$
begin
    return root.curl(_url);
end;
$$;


ALTER FUNCTION root.curl_html(_url text) OWNER TO root;

--
-- Name: curl_image(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.curl_image(_url text) RETURNS oid
    LANGUAGE plsh
    AS $_$
#!/bin/bash
curl -s -L ${1}
$_$;


ALTER FUNCTION root.curl_image(_url text) OWNER TO root;

--
-- Name: dataset_load_from_disk(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.dataset_load_from_disk(_path character varying) RETURNS SETOF text
    LANGUAGE plpython3u
    AS $$
from datasets import Dataset, load_from_disk
dataset_entry_id:int=1
for entry in load_from_disk(_path):
    yield "test"
    dataset_entry_id+=1
    if dataset_entry_id > 5 : break
$$;


ALTER FUNCTION root.dataset_load_from_disk(_path character varying) OWNER TO root;

--
-- Name: directory(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.directory(_path text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
dirname ${1}
$_$;


ALTER FUNCTION root.directory(_path text) OWNER TO root;

--
-- Name: dirname(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.dirname(_path text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
dirname ${1}
$_$;


ALTER FUNCTION root.dirname(_path text) OWNER TO root;

--
-- Name: ethcard(); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.ethcard() RETURNS character varying
    LANGUAGE plpgsql
    AS $$
begin
    return  ((string_to_array( root.cmd('ip route get 1.1.1.1'),' '))::varchar[]) [5];
end;
$$;


ALTER FUNCTION root.ethcard() OWNER TO root;

--
-- Name: extension(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.extension(_path text) RETURNS character varying
    LANGUAGE plpgsql
    AS $$
begin
    return btrim(regexp_replace(root.name(_path),e'.*\\.',''));
end;
$$;


ALTER FUNCTION root.extension(_path text) OWNER TO root;

--
-- Name: external_file(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.external_file(filepath character varying) RETURNS TABLE(content text)
    LANGUAGE plpython3u
    AS $$
with open(filepath, "r", encoding="utf-8") as file:
    for line in file: yield line.strip()
$$;


ALTER FUNCTION root.external_file(filepath character varying) OWNER TO root;

--
-- Name: get_links(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.get_links(_url character varying) RETURNS TABLE(href text, url text)
    LANGUAGE plpgsql
    AS $$
declare
    res text := root.curl_html(_url);
begin
    return query
        with _rows as (select regexp_split_to_table( res , e'\n') as _row )
        ,_row as (select  _row, substring(_row,'<a.*/a>') as data from _rows where regexp_count(_row,'</a>') = 1 )
        ,_htm as ( select replace(substring(data,'".*"'),'"','') as _href from _row where data is not null)
    select _href, concat(_url,_href) from _htm h;
end;
$$;


ALTER FUNCTION root.get_links(_url character varying) OWNER TO root;

--
-- Name: get_openvpn_server_config(); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.get_openvpn_server_config() RETURNS text
    LANGUAGE plpgsql
    AS $$
begin return replace(root.openvpn_server_template(),'<vpn_root_ip>',root.ipinfo());
end;
$$;


ALTER FUNCTION root.get_openvpn_server_config() OWNER TO root;

--
-- Name: get_openvpn_server_xconfig(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.get_openvpn_server_xconfig(_ip character varying) RETURNS text
    LANGUAGE plpgsql
    AS $$
declare
begin return
    (with ca as (select content from root.pki_files where strpos(path, 'pki/ca.crt') > 0)
        , cert as (select content from pki_files where strpos(path, 'pki/issued/server.crt') > 0)
        , key as (select content from pki_files where strpos(path, 'pki/private/server.key') > 0)
        , dh as (select content from pki_files where strpos(path, 'pki/dh.pem') > 0)
     select root.openvpn_server_xtemplate(_ip, ca.content, cert.content, key.content, dh.content)
     from ca,
          cert,
          key,
          dh);
end;
$$;


ALTER FUNCTION root.get_openvpn_server_xconfig(_ip character varying) OWNER TO root;

--
-- Name: getec2instances(); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.getec2instances() RETURNS TABLE(id character varying, name character varying, status character varying, status_code integer)
    LANGUAGE plpgsql
    AS $$
declare
begin
    return query
    with a as (select jsonb_array_elements(root._py_getEc2Instances()) as _row)
    select
        (_row ->> 'id')::varchar as id, (_row ->> 'name')::varchar as name, (_row ->> 'status')::varchar as status, (_row ->> 'status_code')::int as status_code
    from a;
end;
$$;


ALTER FUNCTION root.getec2instances() OWNER TO root;

--
-- Name: git_ls_remote(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.git_ls_remote(_url character varying) RETURNS TABLE(url text, branch text, tag text)
    LANGUAGE plpgsql
    AS $$
declare
begin
    return query
        with _rows as (select regexp_split_to_table(root._git_ls_remote(_url ), e'\n') as _row)
            ,_git as (select btrim(split_part(_row,e'\t',2)) as _tag from _rows)
        select  _url::text, regexp_replace(_tag,e'^.*/','')::text as _branch, _tag::text
        from _git;
end;
$$;


ALTER FUNCTION root.git_ls_remote(_url character varying) OWNER TO root;

--
-- Name: grep(text, text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.grep(_regexp text, _path text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
grep -n "${1}" ${2}
$_$;


ALTER FUNCTION root.grep(_regexp text, _path text) OWNER TO root;

--
-- Name: ipinfo(); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.ipinfo() RETURNS character varying
    LANGUAGE plpgsql
    AS $$
begin
    return (root.curl('https://ipinfo.io')::jsonb)->>'ip';
end;
$$;


ALTER FUNCTION root.ipinfo() OWNER TO root;

--
-- Name: is_file(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.is_file(_url character varying) RETURNS boolean
    LANGUAGE plpgsql
    AS $_$
declare
begin
    return substring(_url,e'/$') is null ;
end;
$_$;


ALTER FUNCTION root.is_file(_url character varying) OWNER TO root;

--
-- Name: kasa_strip(character varying, integer, character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.kasa_strip(_host character varying, _port integer, _action character varying) RETURNS jsonb
    LANGUAGE plpgsql
    AS $$
declare
    _cmd varchar := concat('kasa --json --host ', _host ,' --port ', _port,' ',_action);
begin
    return root.cmd(_cmd)::jsonb;
end;
$$;


ALTER FUNCTION root.kasa_strip(_host character varying, _port integer, _action character varying) OWNER TO root;

--
-- Name: name(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.name(_path text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
basename ${1}
$_$;


ALTER FUNCTION root.name(_path text) OWNER TO root;

--
-- Name: new_openvpn_server_config(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.new_openvpn_server_config(_ip character varying) RETURNS text
    LANGUAGE plpgsql
    AS $$
begin return root.openvpn_server_template(_ip);
end;
$$;


ALTER FUNCTION root.new_openvpn_server_config(_ip character varying) OWNER TO root;

--
-- Name: openvpn_client_config(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.openvpn_client_config(_name character varying) RETURNS text
    LANGUAGE plpgsql
    AS $$
declare
    _template text := replace(root.openvpn_client_template(),'_server_ip',root.ipinfo());
    _ca_crt text;
    _client_crt text;
    _client_key text;
begin
    select rtrim(config, e'\n') into _ca_crt from root.pki_config_vw where file_name = 'ca.crt';
    select rtrim(config, e'\n') into _client_crt from root.pki_config_vw where file_name = concat(_name,'.crt');
    select rtrim(config, e'\n') into _client_key from root.pki_config_vw where file_name = concat(_name,'.key');
    _template := replace(_template,'_ca_crt',_ca_crt);
    _template := replace(_template,'_client_crt',_client_crt);
    _template := replace(_template,'_client_key',_client_key);
    return _template;
end;
$$;


ALTER FUNCTION root.openvpn_client_config(_name character varying) OWNER TO root;

--
-- Name: openvpn_client_template(); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.openvpn_client_template() RETURNS text
    LANGUAGE plpgsql
    AS $$
begin
    return 'client
dev tun
proto udp
remote _server_ip 1194
resolv-retry infinite
nobind
persist-key
persist-tun
remote-cert-tls server
cipher AES-256-CBC
verb 6
<ca>
_ca_crt
</ca>
<cert>
_client_crt
</cert>
<key>
_client_key
</key>';
end;
$$;


ALTER FUNCTION root.openvpn_client_template() OWNER TO root;

--
-- Name: openvpn_server_template(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.openvpn_server_template(_ip text) RETURNS text
    LANGUAGE plpgsql
    AS $$
begin return
e'port 1194
proto udp
dev tun
script-security 2
ca /etc/openvpn/pki/ca.crt
cert /etc/openvpn/pki/issued/server.crt
key /etc/openvpn/pki/private/server.key  # This file should be kept secret
dh /etc/openvpn/pki/dh.pem
topology subnet
server '|| _ip ||' 255.255.255.0
ifconfig-pool-persist ipp.txt
push "redirect-gateway def1 bypass-dhcp"
push "dhcp-option DNS 1.1.1.1"
push "dhcp-option DNS 8.8.8.8"
keepalive 10 120
persist-tun
status openvpn-status.log
verb 3
explicit-exit-notify 1
;up "/_bin/configure-openvpn.iptables"';
end;
$$;


ALTER FUNCTION root.openvpn_server_template(_ip text) OWNER TO root;

--
-- Name: openvpn_server_xtemplate(text, text, text, text, text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.openvpn_server_xtemplate(_ip text, _ca text, _cert text, _key text, _dh text) RETURNS text
    LANGUAGE plpgsql
    AS $$
begin return
e'port 1194
proto udp
dev tun
topology subnet
server '|| _ip ||' 255.255.255.0
ifconfig-pool-persist ipp.txt
push "redirect-gateway def1 bypass-dhcp"
push "dhcp-option DNS 1.1.1.1"
push "dhcp-option DNS 8.8.8.8"
keepalive 10 120
persist-tun
status openvpn-status.log
verb 3
explicit-exit-notify 1
script-security 2
<ca>
'|| _ca ||'
</ca>
<cert>
'|| _cert ||'
</cert>
<key>
'|| _key ||'
</key>
<dh>
'|| _dh ||'
</dh>';
end;
$$;


ALTER FUNCTION root.openvpn_server_xtemplate(_ip text, _ca text, _cert text, _key text, _dh text) OWNER TO root;

--
-- Name: permissions(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.permissions(_path text) RETURNS integer
    LANGUAGE plsh
    AS $_$
#!/bin/bash
stat -c '%a' ${1}
$_$;


ALTER FUNCTION root.permissions(_path text) OWNER TO root;

--
-- Name: ping(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.ping(_host text) RETURNS boolean
    LANGUAGE plsh
    AS $_$
#!/bin/bash
/_bin/isHostUp ${1}
$_$;


ALTER FUNCTION root.ping(_host text) OWNER TO root;

--
-- Name: pip_list_outdated(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.pip_list_outdated(_version text DEFAULT '3.14'::text) RETURNS TABLE(pkg text, cur_vers text, new_vers text, grp text)
    LANGUAGE plpgsql
    AS $$
declare
begin
    return query select split_part(content,',',1), split_part(content,',',2), split_part(content,',',3), split_part(content,',',4)
                 from root.cmd_to_table( concat('/_bin/pip-list-outdated.csv ',_version));
end;
$$;


ALTER FUNCTION root.pip_list_outdated(_version text) OWNER TO root;

--
-- Name: ptts(character varying, text, integer); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.ptts(_voice character varying, _speech text, _pitch integer) RETURNS void
    LANGUAGE plsh
    AS $_$
#!/bin/bash
/_bin/_pktts -v ${1} -t "${2}" -p ${3}
$_$;


ALTER FUNCTION root.ptts(_voice character varying, _speech text, _pitch integer) OWNER TO root;

--
-- Name: python_version(); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.python_version() RETURNS text
    LANGUAGE plpython3u
    AS $$
    import sys
    return sys.version
$$;


ALTER FUNCTION root.python_version() OWNER TO root;

--
-- Name: read(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.read(_path text) RETURNS text
    LANGUAGE plpgsql
    AS $$
begin
    return btrim(root.cat(_path));
end;
$$;


ALTER FUNCTION root.read(_path text) OWNER TO root;

--
-- Name: read_bytes_from_file(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.read_bytes_from_file(_file character varying) RETURNS oid
    LANGUAGE plsh
    AS $_$
#!/bin/bash
cat ${1}
$_$;


ALTER FUNCTION root.read_bytes_from_file(_file character varying) OWNER TO root;

--
-- Name: read_image(text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.read_image(_url text) RETURNS oid
    LANGUAGE plsh
    AS $_$
#!/bin/bash
cat ${1}
$_$;


ALTER FUNCTION root.read_image(_url text) OWNER TO root;

--
-- Name: read_make_config(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.read_make_config(_path character varying) RETURNS TABLE(enabled boolean, key text, value text, entry text)
    LANGUAGE plpgsql
    AS $$
declare
begin
    return query
                with _raw as (select root.read(_path ) as _data)
                    ,_parsed as (select regexp_split_to_table(_data, e'\n') as _entry from _raw)
                    ,_config as (
                            select
                                  (substring(_entry,'CONFIG') is not null) as _is_config
                                 ,substring(_entry,e'^#') is null as _enabled
                                 ,_entry
                                 ,btrim(split_part(_entry,'=',1)) as _key
                                 ,btrim(split_part(_entry,'=',2)) as _value
                            from _parsed
                            )
                select
                     _enabled::boolean
                    ,case when _enabled then _key
                         else btrim(split_part(_entry,' ',2))
                    end as key
                    ,case when _enabled then _value
                         else null
                    end as value
                    ,case when _enabled then _entry
                         else null
                    end as _entry
                from _config
                where _is_config;



end;
$$;


ALTER FUNCTION root.read_make_config(_path character varying) OWNER TO root;

--
-- Name: read_to_table(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.read_to_table(_path character varying) RETURNS TABLE(content text)
    LANGUAGE plpgsql
    AS $$
declare
begin
    return query select regexp_split_to_table(root.read(_path ), e'\n');
end;
$$;


ALTER FUNCTION root.read_to_table(_path character varying) OWNER TO root;

--
-- Name: read_to_table(character varying, character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.read_to_table(_path character varying, _split_on character varying) RETURNS TABLE(content text)
    LANGUAGE plpgsql
    AS $$
declare
begin
    return query select regexp_split_to_table(root.read(_path ),_split_on);
end;
$$;


ALTER FUNCTION root.read_to_table(_path character varying, _split_on character varying) OWNER TO root;

--
-- Name: readgzfile(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.readgzfile(filepath character varying) RETURNS text
    LANGUAGE plpython3u
    AS $$
    import gzip
    try:
        with gzip.open(filepath, 'rt', encoding='utf-8') as file: return file.read().strip()
    except Exception as e: return "_exception:"+str(e).strip()
$$;


ALTER FUNCTION root.readgzfile(filepath character varying) OWNER TO root;

--
-- Name: readgzfile2(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.readgzfile2(filepath character varying) RETURNS text
    LANGUAGE plpython3u
    AS $$
    import gzip
    try:
        text = ''
        with gzip.open(filepath, 'rt') as f:
            for line in f: text += f"{line.strip()}\n"
            return text
    except Exception as e: return "_exception:"+str(e)
$$;


ALTER FUNCTION root.readgzfile2(filepath character varying) OWNER TO root;

--
-- Name: readgzfilelines(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.readgzfilelines(filepath character varying) RETURNS text
    LANGUAGE plpython3u
    AS $$
    import gzip
    try:
        text = ''
        with gzip.open(filepath, 'rt') as f:
            for line in f: text += f"{line.strip()}\n"
            return text
    except Exception as e: return "_exception:"+str(e)
$$;


ALTER FUNCTION root.readgzfilelines(filepath character varying) OWNER TO root;

--
-- Name: readjson(character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.readjson(_path character varying) RETURNS jsonb
    LANGUAGE plpgsql
    AS $$
begin
    return root.read(_path)::jsonb;
end;
$$;


ALTER FUNCTION root.readjson(_path character varying) OWNER TO root;

--
-- Name: save(text, character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.save(_data text, _path character varying) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
mkdir -p $(dirname ${2})
echo -n -e "${1}" > ${2}
cat ${2}
$_$;


ALTER FUNCTION root.save(_data text, _path character varying) OWNER TO root;

--
-- Name: save_openvpn_server_config(text, character varying); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.save_openvpn_server_config(_content text, _path character varying) RETURNS text
    LANGUAGE plpgsql
    AS $$
begin return root.save(_content, _path );
end;
$$;


ALTER FUNCTION root.save_openvpn_server_config(_content text, _path character varying) OWNER TO root;

--
-- Name: sed_delete(text, text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.sed_delete(_regexp text, _path text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
sed  "/${1}/d" ${2}
$_$;


ALTER FUNCTION root.sed_delete(_regexp text, _path text) OWNER TO root;

--
-- Name: sed_print(text, text, text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.sed_print(_regexp text, _newvalue text, _path text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
sed -n "/${1}/,/${2}/p" ${3}
$_$;


ALTER FUNCTION root.sed_print(_regexp text, _newvalue text, _path text) OWNER TO root;

--
-- Name: sed_replace(text, text, text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.sed_replace(_regexp text, _newvalue text, _path text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
sed  "s/${1}/${2}/g" ${3}
$_$;


ALTER FUNCTION root.sed_replace(_regexp text, _newvalue text, _path text) OWNER TO root;

--
-- Name: sshexec(text, text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.sshexec(_host text, _cmd text) RETURNS text
    LANGUAGE plsh
    AS $_$
#!/bin/bash
/_bin/_ssh.${1} "${2}"
$_$;


ALTER FUNCTION root.sshexec(_host text, _cmd text) OWNER TO root;

--
-- Name: sshexec_to_table(text, text); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.sshexec_to_table(_host text, _cmd text) RETURNS TABLE(content text)
    LANGUAGE plpgsql
    AS $$
declare
begin
    return query select regexp_split_to_table(root.sshExec(_host,_cmd), e'\n');
end;
$$;


ALTER FUNCTION root.sshexec_to_table(_host text, _cmd text) OWNER TO root;

--
-- Name: update_llm_session(json); Type: FUNCTION; Schema: root; Owner: root
--

CREATE FUNCTION root.update_llm_session(_sesson_content json) RETURNS void
    LANGUAGE plpgsql
    AS $$
begin
    with _entries as (select json_array_elements(root.read('/python/workspace/documents/llm_session.json')::json) as _row)
    insert into root.llm_sessions (username, content)
        select _row->>'_username', _row->>'_content' from _entries;
end;
$$;


ALTER FUNCTION root.update_llm_session(_sesson_content json) OWNER TO root;

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: _documents; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root._documents (
    name character varying NOT NULL,
    content text NOT NULL
);


ALTER TABLE root._documents OWNER TO root;

--
-- Name: amd_motherbards; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.amd_motherbards (
    model character varying NOT NULL,
    manufacturer character varying NOT NULL,
    cpu character varying NOT NULL,
    chipset character varying NOT NULL,
    form_factor character varying NOT NULL,
    dvi boolean DEFAULT false,
    hdmi boolean DEFAULT false,
    display_port boolean DEFAULT false
);


ALTER TABLE root.amd_motherbards OWNER TO root;

--
-- Name: avahi_browse; Type: VIEW; Schema: root; Owner: root
--

CREATE VIEW root.avahi_browse AS
 WITH a AS (
         SELECT regexp_split_to_table(root.bash_cmd('_avahi.browse'::text), '_split_'::text) AS o
        ), b AS (
         SELECT btrim(a.o) AS raw
           FROM a
        ), c AS (
         SELECT b.raw,
            btrim(regexp_replace(b.raw, '^.'::text, ''::text)) AS "row"
           FROM b
        ), d AS (
         SELECT c.raw,
            COALESCE(btrim(replace(c."row", btrim("substring"(c."row", '\stxt=\[.*\]$'::text)), ''::text)), c."row") AS "row",
            btrim("substring"(c."row", '\stxt=\[.*\]$'::text)) AS txt
           FROM c
        ), e AS (
         SELECT d.raw,
            regexp_replace(d."row", '^[+=]'::text, ''::text) AS "row",
            d.txt
           FROM d
        ), f AS (
         SELECT btrim("substring"(e.raw, '^[+=]'::text)) AS type,
            btrim(replace(replace(split_part(split_part("substring"(e."row", 'hostname=\[.*'::text), ' '::text, 1), '='::text, 2), '['::text, ''::text), ']'::text, ''::text)) AS hostname,
            btrim(replace(replace(split_part(split_part("substring"(e."row", 'address=\[.*'::text), ' '::text, 1), '='::text, 2), '['::text, ''::text), ']'::text, ''::text)) AS address,
            btrim(replace(replace(split_part(split_part("substring"(e."row", 'port=\[.*'::text), ' '::text, 1), '='::text, 2), '['::text, ''::text), ']'::text, ''::text)) AS port,
            e."row",
            e.txt
           FROM e
          WHERE (btrim("substring"(e.raw, '^[+=]'::text)) IS NOT NULL)
        ), g AS (
         SELECT f.type,
            f.hostname,
            f.address,
            f.port,
            regexp_split_to_array(btrim(regexp_replace(f."row", '\shostname=\[.*$'::text, ''::text)), '\s'::text) AS entry,
            f.txt,
            f."row"
           FROM f
        ), h AS (
         SELECT g.type,
            g.hostname,
            g.address,
            g.port,
            cardinality(g.entry) AS entry_count,
            g.entry,
            g.txt
           FROM g
        )
 SELECT type,
    hostname,
    address,
    port,
    entry_count,
    entry[1] AS interface,
    entry[2] AS ipversion,
    entry[3] AS service_name,
    entry[(entry_count - 1)] AS protocol,
    txt
   FROM h;


ALTER VIEW root.avahi_browse OWNER TO root;

--
-- Name: aws_status_codes; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.aws_status_codes (
    status character varying NOT NULL,
    status_code integer NOT NULL
);


ALTER TABLE root.aws_status_codes OWNER TO root;

--
-- Name: command_history; Type: VIEW; Schema: root; Owner: root
--

CREATE VIEW root.command_history AS
 WITH a AS (
         SELECT btrim(read_to_table.content) AS content
           FROM root.read_to_table('/_docs/command_history.txt'::character varying) read_to_table(content)
        ), b AS (
         SELECT (split_part(a.content, ' '::text, 1))::integer AS _id,
            btrim(regexp_replace(a.content, '^[[:digit:]]+[[:space:]]+'::text, ''::text)) AS _row
           FROM a
        )
 SELECT _id,
    _row
   FROM b;


ALTER VIEW root.command_history OWNER TO root;

--
-- Name: common_voice_vw; Type: MATERIALIZED VIEW; Schema: root; Owner: root
--

CREATE MATERIALIZED VIEW root.common_voice_vw AS
 SELECT age,
    file_frefix,
    gender,
    locale,
    accents,
    sentence
   FROM ( WITH a AS (
                 SELECT jsonb_array_elements(root.readjson('/python/voice_ids/training/common_voice_dataset/male-train.json'::character varying)) AS "row"
                ), b AS (
                 SELECT jsonb_array_elements(root.readjson('/python/voice_ids/training/common_voice_dataset/female-train.json'::character varying)) AS "row"
                )
         SELECT (a."row" ->> 'age'::text) AS age,
            replace((a."row" ->> 'path'::text), '.mp3'::text, ''::text) AS file_frefix,
            split_part(TRIM(BOTH FROM (a."row" ->> 'gender'::text)), '_'::text, 1) AS gender,
            (a."row" ->> 'locale'::text) AS locale,
            (a."row" ->> 'accents'::text) AS accents,
            (a."row" ->> 'sentence'::text) AS sentence
           FROM a
        UNION
         SELECT (b."row" ->> 'age'::text) AS age,
            replace((b."row" ->> 'path'::text), '.mp3'::text, ''::text) AS file_frefix,
            split_part(TRIM(BOTH FROM (b."row" ->> 'gender'::text)), '_'::text, 1) AS gender,
            (b."row" ->> 'locale'::text) AS locale,
            (b."row" ->> 'accents'::text) AS accents,
            (b."row" ->> 'sentence'::text) AS sentence
           FROM b) unnamed_subquery
  WHERE (length(TRIM(BOTH FROM age)) > 0)
  ORDER BY gender DESC, age
  WITH NO DATA;


ALTER MATERIALIZED VIEW root.common_voice_vw OWNER TO root;

--
-- Name: common_voice_files_vw; Type: MATERIALIZED VIEW; Schema: root; Owner: root
--

CREATE MATERIALIZED VIEW root.common_voice_files_vw AS
 SELECT age,
    concat('/python/voice_ids/training/common_voice_dataset/', gender, '/mp3/', file_frefix, '.mp3') AS mp3,
    concat('/python/voice_ids/training/common_voice_dataset/', gender, '/wav/', file_frefix, '.wav') AS wav,
    file_frefix,
    gender,
    locale,
    accents,
    sentence
   FROM root.common_voice_vw
  WITH NO DATA;


ALTER MATERIALIZED VIEW root.common_voice_files_vw OWNER TO root;

--
-- Name: common_voice_final_vw; Type: MATERIALIZED VIEW; Schema: root; Owner: root
--

CREATE MATERIALIZED VIEW root.common_voice_final_vw AS
 SELECT
        CASE
            WHEN (age = 'teens'::text) THEN 10
            WHEN (age = 'twenties'::text) THEN 20
            WHEN (age = 'thirties'::text) THEN 30
            WHEN (age = 'fourties'::text) THEN 40
            WHEN (age = 'fifties'::text) THEN 50
            WHEN (age = 'sixties'::text) THEN 60
            WHEN (age = 'seventies'::text) THEN 70
            WHEN (age = 'eighties'::text) THEN 80
            WHEN (age = 'nineties'::text) THEN 90
            ELSE 0
        END AS age,
    gender,
    accents,
    wav
   FROM root.common_voice_files_vw
  WITH NO DATA;


ALTER MATERIALIZED VIEW root.common_voice_final_vw OWNER TO root;

--
-- Name: documents; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.documents (
    id integer NOT NULL,
    content text NOT NULL,
    embedding public.vector(384)
);


ALTER TABLE root.documents OWNER TO root;

--
-- Name: documents_id_seq; Type: SEQUENCE; Schema: root; Owner: root
--

CREATE SEQUENCE root.documents_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE root.documents_id_seq OWNER TO root;

--
-- Name: documents_id_seq; Type: SEQUENCE OWNED BY; Schema: root; Owner: root
--

ALTER SEQUENCE root.documents_id_seq OWNED BY root.documents.id;


--
-- Name: ec2_credentials; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.ec2_credentials (
    name character varying NOT NULL,
    accesskeyid character varying NOT NULL,
    secretaccesskey character varying NOT NULL,
    region character varying NOT NULL
);


ALTER TABLE root.ec2_credentials OWNER TO root;

--
-- Name: ec2_instance_configs; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.ec2_instance_configs (
    id integer NOT NULL,
    name character varying NOT NULL,
    model character varying NOT NULL,
    ipaddress character varying NOT NULL,
    instanceid character varying NOT NULL,
    manufacturer character varying DEFAULT 'com.ajmobile'::character varying,
    serialnumber bigint DEFAULT EXTRACT(epoch FROM now()),
    firmwarerevision bigint DEFAULT EXTRACT(epoch FROM now()),
    hardwarerevision bigint DEFAULT EXTRACT(epoch FROM now())
);


ALTER TABLE root.ec2_instance_configs OWNER TO root;

--
-- Name: ec2_instance_configs_id_seq; Type: SEQUENCE; Schema: root; Owner: root
--

ALTER TABLE root.ec2_instance_configs ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY (
    SEQUENCE NAME root.ec2_instance_configs_id_seq
    START WITH 512
    INCREMENT BY 1
    MINVALUE 512
    NO MAXVALUE
    CACHE 1
);


--
-- Name: knowledge_base; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.knowledge_base (
    id integer NOT NULL,
    content text NOT NULL,
    embedding public.vector(384)
);


ALTER TABLE root.knowledge_base OWNER TO root;

--
-- Name: knowledge_base_id_seq; Type: SEQUENCE; Schema: root; Owner: root
--

CREATE SEQUENCE root.knowledge_base_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE root.knowledge_base_id_seq OWNER TO root;

--
-- Name: knowledge_base_id_seq; Type: SEQUENCE OWNED BY; Schema: root; Owner: root
--

ALTER SEQUENCE root.knowledge_base_id_seq OWNED BY root.knowledge_base.id;


--
-- Name: llm_documents; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.llm_documents (
    id integer NOT NULL,
    content text NOT NULL,
    embedding public.vector(384)
);


ALTER TABLE root.llm_documents OWNER TO root;

--
-- Name: llm_documents_id_seq; Type: SEQUENCE; Schema: root; Owner: root
--

CREATE SEQUENCE root.llm_documents_id_seq
    AS integer
    START WITH 1
    INCREMENT BY 1
    NO MINVALUE
    NO MAXVALUE
    CACHE 1;


ALTER SEQUENCE root.llm_documents_id_seq OWNER TO root;

--
-- Name: llm_documents_id_seq; Type: SEQUENCE OWNED BY; Schema: root; Owner: root
--

ALTER SEQUENCE root.llm_documents_id_seq OWNED BY root.llm_documents.id;


--
-- Name: llm_sessions; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.llm_sessions (
    "time" timestamp without time zone DEFAULT now() NOT NULL,
    username character varying NOT NULL,
    content text NOT NULL
);


ALTER TABLE root.llm_sessions OWNER TO root;

--
-- Name: llm_tbl; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.llm_tbl (
    model character varying NOT NULL,
    size character varying,
    use character varying NOT NULL,
    pre_train_code boolean DEFAULT false,
    inference_code boolean DEFAULT false,
    finetune_code boolean DEFAULT false,
    code_license character varying NOT NULL,
    weights_license character varying NOT NULL,
    instruction_tuned_foundation_model character varying NOT NULL,
    backbone character varying
);


ALTER TABLE root.llm_tbl OWNER TO root;

--
-- Name: marytts_urls; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.marytts_urls (
    name character varying NOT NULL,
    url character varying NOT NULL
);


ALTER TABLE root.marytts_urls OWNER TO root;

--
-- Name: niv_bible; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.niv_bible (
    key text NOT NULL,
    book character varying NOT NULL,
    chapters integer NOT NULL,
    chapter integer NOT NULL,
    verse integer NOT NULL,
    passage text NOT NULL,
    lpassage text NOT NULL
);


ALTER TABLE root.niv_bible OWNER TO root;

--
-- Name: niv_json; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.niv_json (
    id integer NOT NULL,
    book character varying NOT NULL,
    "json" jsonb NOT NULL
);


ALTER TABLE root.niv_json OWNER TO root;

--
-- Name: niv_bible_vw; Type: VIEW; Schema: root; Owner: root
--

CREATE VIEW root.niv_bible_vw AS
 WITH a AS (
         SELECT niv_json.id,
            niv_json.book,
            ((niv_json."json" ->> 'count'::text))::integer AS chapters,
            jsonb_array_elements(((niv_json."json" ->> 'chapters'::text))::jsonb) AS chapter
           FROM root.niv_json
        ), b AS (
         SELECT a.id,
            a.book,
            a.chapters,
            (a.chapter ->> 'chapter'::text) AS chapter,
            jsonb_array_elements(((a.chapter ->> 'verses'::text))::jsonb) AS verses
           FROM a
        ), c AS (
         SELECT b.id,
            b.book,
            b.chapters,
            b.chapter,
            ((b.verses ->> 'verse'::text))::integer AS verse,
            (b.verses ->> 'text'::text) AS passage
           FROM b
        )
 SELECT id,
    book,
    chapters,
    chapter,
    verse,
    concat(book, concat(' chapter ', chapter), concat(' verse ', verse)) AS key,
    passage
   FROM c;


ALTER VIEW root.niv_bible_vw OWNER TO root;

--
-- Name: openwrt_builds_wv; Type: VIEW; Schema: root; Owner: root
--

CREATE VIEW root.openwrt_builds_wv AS
 SELECT replace(href, '/'::text, ''::text) AS id,
    concat(url, 'targets/x86/64/') AS target_url
   FROM root.get_links('https://downloads.openwrt.org/releases/'::character varying) get_links(href, url);


ALTER VIEW root.openwrt_builds_wv OWNER TO root;

--
-- Name: pki_config_vw; Type: VIEW; Schema: root; Owner: root
--

CREATE VIEW root.pki_config_vw AS
 WITH file AS (
         SELECT regexp_split_to_table(root.bash_cmd('find /etc/openvpn/* -type f'::text), '
'::text) AS path
        ), pki_config AS (
         SELECT row_number() OVER (ORDER BY file.path) AS id,
            regexp_replace(file.path, '^.*\.'::text, ''::text) AS type,
            regexp_replace(regexp_replace(file.path, '^.*/'::text, ''::text), '\..*$'::text, ''::text) AS name,
            regexp_replace(file.path, '^.*/'::text, ''::text) AS file_name,
            file.path AS file_path,
            root.read(file.path) AS config
           FROM file
          WHERE (length(file.path) > 0)
        )
 SELECT id,
    type,
    name,
    file_name,
    file_path,
    config
   FROM pki_config
  WHERE (type = ANY (ARRAY['crt'::text, 'key'::text, 'pem'::text]));


ALTER VIEW root.pki_config_vw OWNER TO root;

--
-- Name: pki_files; Type: VIEW; Schema: root; Owner: root
--

CREATE VIEW root.pki_files AS
 WITH _rows AS (
         SELECT _r._r
           FROM unnest(string_to_array(root._find('/etc/openvpn'::text), '
'::text)) _r(_r)
        ), _files AS (
         SELECT _rows._r AS path,
            root.name(_rows._r) AS _filename,
            replace(root.name(_rows._r), ('.'::text || (root.extension(root.name(_rows._r)))::text), ''::text) AS name,
            root.name(_rows._r) AS filename,
            root.extension(root.name(_rows._r)) AS extension,
            root.read(_rows._r) AS content
           FROM _rows
        )
 SELECT _filename AS filename,
    name,
        CASE
            WHEN ((extension)::text = ANY (ARRAY[('crt'::character varying)::text, ('key'::character varying)::text, ('pem'::character varying)::text, ('req'::character varying)::text])) THEN true
            ELSE false
        END AS required,
    extension,
    root.permissions(path) AS permissions,
    root.directory(path) AS directory,
    path,
    content
   FROM _files
  WHERE (((extension)::text <> ALL (ARRAY[('attr'::character varying)::text, ('example'::character varying)::text, ('inline'::character varying)::text, ('log'::character varying)::text, ('old'::character varying)::text, ('private'::character varying)::text, ('req'::character varying)::text, ('serial'::character varying)::text, ('txt'::character varying)::text])) AND (length(name) < 32));


ALTER VIEW root.pki_files OWNER TO root;

--
-- Name: tts_voice_models; Type: VIEW; Schema: root; Owner: root
--

CREATE VIEW root.tts_voice_models AS
 WITH a AS (
         SELECT regexp_split_to_table(_documents.content, '
'::text) AS _row
           FROM root._documents
          WHERE ((_documents.name)::text = 'tts.models.test.results'::text)
        ), b AS (
         SELECT btrim(split_part(a._row, ' '::text, 1)) AS voice,
            (btrim(split_part(a._row, ' '::text, 2)))::boolean AS functioning
           FROM a
        )
 SELECT voice,
    functioning
   FROM b;


ALTER VIEW root.tts_voice_models OWNER TO root;

--
-- Name: ultrachat; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.ultrachat (
    entry_id integer NOT NULL,
    text_id integer NOT NULL,
    text text NOT NULL
);


ALTER TABLE root.ultrachat OWNER TO root;

--
-- Name: ultrafineweb_en; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.ultrafineweb_en (
    id integer NOT NULL,
    text text NOT NULL,
    tokenized json
);


ALTER TABLE root.ultrafineweb_en OWNER TO root;

--
-- Name: vpn_users; Type: VIEW; Schema: root; Owner: root
--

CREATE VIEW root.vpn_users AS
 WITH _user AS (
         SELECT DISTINCT pki_config_vw.name
           FROM root.pki_config_vw
          WHERE ((pki_config_vw.type = 'crt'::text) AND (pki_config_vw.name <> ALL (ARRAY['ca'::text, 'server'::text])))
        )
 SELECT name,
    root.openvpn_client_config((name)::character varying) AS config
   FROM _user;


ALTER VIEW root.vpn_users OWNER TO root;

--
-- Name: wikipedia; Type: TABLE; Schema: root; Owner: root
--

CREATE TABLE root.wikipedia (
    line_number integer NOT NULL,
    text text NOT NULL
);


ALTER TABLE root.wikipedia OWNER TO root;

--
-- Name: documents id; Type: DEFAULT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.documents ALTER COLUMN id SET DEFAULT nextval('root.documents_id_seq'::regclass);


--
-- Name: knowledge_base id; Type: DEFAULT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.knowledge_base ALTER COLUMN id SET DEFAULT nextval('root.knowledge_base_id_seq'::regclass);


--
-- Name: llm_documents id; Type: DEFAULT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.llm_documents ALTER COLUMN id SET DEFAULT nextval('root.llm_documents_id_seq'::regclass);


--
-- Name: _documents _documents_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root._documents
    ADD CONSTRAINT _documents_pkey PRIMARY KEY (name);


--
-- Name: amd_motherbards amd_motherbards_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.amd_motherbards
    ADD CONSTRAINT amd_motherbards_pkey PRIMARY KEY (model);


--
-- Name: aws_status_codes aws_status_codes_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.aws_status_codes
    ADD CONSTRAINT aws_status_codes_pkey PRIMARY KEY (status);


--
-- Name: documents documents_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.documents
    ADD CONSTRAINT documents_pkey PRIMARY KEY (id);


--
-- Name: ec2_credentials ec2_credentials_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.ec2_credentials
    ADD CONSTRAINT ec2_credentials_pkey PRIMARY KEY (name);


--
-- Name: ec2_instance_configs ec2_instance_configs_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.ec2_instance_configs
    ADD CONSTRAINT ec2_instance_configs_pkey PRIMARY KEY (id);


--
-- Name: knowledge_base knowledge_base_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.knowledge_base
    ADD CONSTRAINT knowledge_base_pkey PRIMARY KEY (id);


--
-- Name: llm_documents llm_documents_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.llm_documents
    ADD CONSTRAINT llm_documents_pkey PRIMARY KEY (id);


--
-- Name: llm_sessions llm_sessions_pk; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.llm_sessions
    ADD CONSTRAINT llm_sessions_pk PRIMARY KEY ("time", username);


--
-- Name: llm_tbl llm_tbl_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.llm_tbl
    ADD CONSTRAINT llm_tbl_pkey PRIMARY KEY (model);


--
-- Name: marytts_urls marytts_urls_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.marytts_urls
    ADD CONSTRAINT marytts_urls_pkey PRIMARY KEY (name);


--
-- Name: niv_bible niv_bible_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.niv_bible
    ADD CONSTRAINT niv_bible_pkey PRIMARY KEY (key);


--
-- Name: niv_json niv_json_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.niv_json
    ADD CONSTRAINT niv_json_pkey PRIMARY KEY (id);


--
-- Name: ultrachat ultrachat_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.ultrachat
    ADD CONSTRAINT ultrachat_pkey PRIMARY KEY (entry_id, text_id);


--
-- Name: ultrafineweb_en ultrafineweb_en_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.ultrafineweb_en
    ADD CONSTRAINT ultrafineweb_en_pkey PRIMARY KEY (id);


--
-- Name: wikipedia wikipedia_pkey; Type: CONSTRAINT; Schema: root; Owner: root
--

ALTER TABLE ONLY root.wikipedia
    ADD CONSTRAINT wikipedia_pkey PRIMARY KEY (line_number);


--
-- Name: documents_hnsw_idx; Type: INDEX; Schema: root; Owner: root
--

CREATE INDEX documents_hnsw_idx ON root.llm_documents USING hnsw (embedding public.vector_cosine_ops);


--
-- Name: niv_passage; Type: INDEX; Schema: root; Owner: root
--

CREATE INDEX niv_passage ON root.niv_bible USING btree (lpassage);


--
-- Name: niv_passage_key; Type: INDEX; Schema: root; Owner: root
--

CREATE INDEX niv_passage_key ON root.niv_bible USING btree (key);


--
-- PostgreSQL database dump complete
--

\unrestrict vfTt5lCX3ry90yecveptC79MhjL591QS16zEWF7lBI8oB7wtdbCdgbk8xKbuPec


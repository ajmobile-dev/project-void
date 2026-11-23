#!/usr/bin/env python

from G4dn_12xlarge_gemma4_server import *
from G4dn_LP_voice2face import *

start_time = time.time()
_config: InitConfig = InitConfig.build(args.config_json_filepath)

def load_model():
    if args.override_ctx > 0:
        print(f"context_window_size = {args.override_ctx}")



    model = Gemma4Server(
        _config.gguf_file,
        _config.mmproj_file,
        verbose=args.verbose,
        threads=_config.threads,
    )
    print("[SUCCESS] Core LLM Engine Context loaded and stabilized.")

    with open(_config.instruction_path, "r") as f:
        system_instructions: str = (
            f.read().strip().replace("@_max_new_tokens", str(args.max_new_tokens))
        )

    init_prompts: list[str] = ["State Your full designation, the time and date please."]
    for init_prompt in init_prompts:
        payload = Gemma4Server.basic_message(system_instructions, init_prompt)
        print("user:", f'"{init_prompt}"')


        _inference_time = time.time()
        #for word in model.stream_inference(payload, args.max_new_tokens):
        #    print(word, end="", flush=True)

        response = model.multi_inference(messages=payload)
        print(response)
        print("inference completed in", getTotalRuntime(_inference_time))

    daemon = Pyro5.api.Daemon(host="0.0.0.0", port=40080)
    daemon_uri = (
        str(daemon.register(obj_or_class=model, objectId=_config.server_name))
        .lower()
        .replace("0.0.0.0", socket.gethostname())
    )
    print(f"startup complete: {daemon_uri}")
    daemon.requestLoop()



def load_face_engine():
    __port = int(_config.port+1)
    service_instance = TalkingHeadService(args.img)
    daemon = Pyro5.api.Daemon(host="0.0.0.0", port=40081)
    uri = daemon.register(service_instance, objectId="face")
    print(f"Talking Head Service warm and listening on: {uri}")
    print(f"startup complete: {uri}")
    daemon.requestLoop()


if __name__ == "__main__":
    clear_console()

    model_thread:threading.Thread = threading.Thread(target=load_model, daemon=True)
    face_thread:threading.Thread = threading.Thread(target=load_face_engine, daemon=True)
    model_thread.start()
    face_thread.start()
    model_thread.join()
    face_thread.join()


    printTotalRuntime(start_time)
    print(f"kill -9 {os.getpid()}")

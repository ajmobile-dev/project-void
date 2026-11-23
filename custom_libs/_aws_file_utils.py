
instance_0_id_file="/aws/instance-0.id"
def instance_0()->str:
    global instance_0_id_file
    with open(instance_0_id_file, "r") as file:
        return file.readline().strip()
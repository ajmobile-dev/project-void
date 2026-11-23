#!/usr/bin/env python
from _base_imports import *
from _llm_imports import *

is_cuda = torch.cuda.is_available()
device = torch.device("cuda" if is_cuda else "cpu")
_use_cpu = not is_cuda
_fp16 = True
_bf16 = False


def printTotalRuntime(start,_message=None):
    end = time.time()
    minutes, seconds = divmod((end - start), 60)
    if _message: message = f"{_message} completed in {int(minutes)} minutes, {int(seconds)} seconds"
    else: message = f"completed in {int(minutes)} minutes, {int(seconds)} seconds"
    print(message)

def new_training_arguments(model_dir)->TrainingArguments:
    global device, _use_cpu, _fp16, _bf16
    return TrainingArguments(
        accelerator_config=AcceleratorConfig(dispatch_batches=False, split_batches=False),
        bf16=_bf16,
        disable_tqdm=False,  # Set to True to hide the bar
        do_eval=False,
        do_predict=False,
        do_train=True,
        fp16=_fp16,
        gradient_accumulation_steps=4,
        learning_rate=2e-5,
        #logging_first_step=True,  # Log metrics on the very first step
        #logging_steps=1,  # Log training loss every 10 update steps
        #logging_strategy="steps",  # or "epoch"
        #log_level="info",  # Options: passive, debug, info, warning, error, critical
        #log_level_replica="info",
        max_grad_norm=0.3,
        max_steps=1,
        num_train_epochs=1,
        output_dir=model_dir,
        per_device_train_batch_size=1,
        remove_unused_columns=True,
        #report_to = "all",  # Set to "tensorboard" or "all" depending on your preference
        save_steps = 1,
        save_strategy = "steps",  # Options: "epoch", "steps", or "no"
        save_total_limit = 2,  # Limits storage by keeping only the 2 latest checkpoints
        use_cpu = _use_cpu,
        warmup_ratio = 0.1,
        weight_decay = 0.01,
        #logging_dir="./model_logs",

        )


class _model_trainer():
    def __init__(self,model,tokenizer,model_dir, max_steps, learning_rate, per_batch,remove_unused_columns:bool=False):
        global device, _use_cpu, _fp16, _bf16
        self.model_dir = model_dir
        self.model = model
        self.tokenizer = tokenizer
        self.remove_unused_columns = remove_unused_columns
        self.trainer = None

    def trainOnDatasetNoSave(self, _dataset: IterableDataset, max_steps: int, learning_rate: float,per_device_train_batch_size: int, max_evals: int = 1):
        self.trainOnDataset(_dataset,max_steps,learning_rate,per_device_train_batch_size, max_evals, False)

    def trainOnDataset(self,_dataset:IterableDataset,max_steps:int, learning_rate:float, per_device_train_batch_size:int,max_evals:int = 1,_save:bool=True):
        print(f"training {self.model_dir}")

        _train_start_time=time.time()

        self.trainer = Trainer(
            processing_class=self.tokenizer,
            model=self.model,
            args=new_training_arguments(self.model_dir)
        )


        __percentage = float(max_evals/len(_dataset))
        split_dataset = _dataset.train_test_split(test_size=__percentage)
        self.trainer.train_dataset = split_dataset["train"]
        self.trainer.eval_dataset = split_dataset["test"]

        self.trainer.args.do_eval = True
        self.trainer.args.max_steps = max_steps
        self.trainer.args.learning_rate = learning_rate
        self.trainer.args.per_device_train_batch_size = per_device_train_batch_size
        self.trainer.args.eval_strategy = "steps"
        self.trainer.args.save_strategy = "steps"
        self.trainer.args.load_best_model_at_end=True
        self.trainer.args.eval_accumulation_steps=4
        self.trainer.args.eval_steps=1
        self.trainer.args.per_device_eval_batch_size = 1
        #else:
        #    self.trainer.args.eval_strategy = "no"
        #    self.trainer.args.save_strategy = "no"
        #    self.trainer.train_dataset = _dataset

        print("training model...")

        self.model.train()
        self.trainer.train()
        self.model.eval()

        printTotalRuntime(_train_start_time, "completed model training")

        if _save:
            self.save()

    """
    def trainOnIterableDatasetNoSave(self,_dataset:IterableDataset,eval_dataset:IterableDataset,max_steps:int, learning_rate:float, per_batch:int):
        self.trainOnIterableDataset(_dataset=_dataset,eval_dataset=eval_dataset,max_steps=max_steps, learning_rate=learning_rate, per_batch=per_batch, _save=False)

    def trainOnIterableDataset(self,_dataset:IterableDataset,eval_dataset:IterableDataset,max_steps:int, learning_rate:float, per_batch:int,_save:bool=True):
        print(f"training {self.model_dir}")
        self.trainer = Trainer(
            processing_class=self.tokenizer,
            model=self.model,
            args=new_training_arguments(self.model_dir, max_steps, learning_rate, per_batch),
            train_dataset=_dataset,
            eval_dataset=eval_dataset
        )
        self.model.train()
        self.trainer.train()
        self.model.eval()
        if _save:
            self.save()


    def trainOnDatasetNoSave(self,_dataset:Dataset,eval_dataset:IterableDataset,max_steps:int, learning_rate:float, per_batch:int):
        self.trainOnDataset(_dataset=_dataset,eval_dataset=eval_dataset,max_steps=max_steps, learning_rate=learning_rate, per_batch=per_batch, _save=False)

    def trainOnDataset(self,_dataset:IterableDataset,eval_dataset:IterableDataset,max_steps:int, learning_rate:float, per_batch:int,_save:bool=True):
        print(f"training {self.model_dir}")
        self.trainer = Trainer(
            processing_class=self.tokenizer,
            model=self.model,
            args=new_training_arguments(self.model_dir, max_steps, learning_rate, per_batch),
            train_dataset=_dataset,
            eval_dataset=eval_dataset
        )
        self.trainer.args.eval_steps = 1
        self.model.train()
        self.trainer.train()
        self.model.eval()
        if _save:
            self.save()

    """


    def save(self):
        print(f"trainer.save_model({self.model_dir})")
        self.trainer.save_model(self.model_dir)
        print(f"tokenizer.save_pretrained({self.model_dir})")
        self.tokenizer.save_pretrained(self.model_dir)
        #print(f"model.save_pretrained({self.model_dir})")
        #self.model.save_pretrained(self.model_dir)





class _managed_model_trainer():
    def __init__(self,model,tokenizer,model_dir,remove_unused_columns:bool=False):
        global device, _use_cpu, _fp16, _bf16
        self.model_dir = model_dir
        self.model = model
        self.tokenizer = tokenizer
        self.remove_unused_columns = remove_unused_columns
        self.trainer = Trainer(
            processing_class=self.tokenizer,
            model=self.model,
            args={},
            train_dataset={},
        )



    def trainOnDataset(self,_dataset:Dataset, max_steps, learning_rate, per_batch):
        print(f"training {self.model_dir}")
        self.trainer.args = new_training_arguments(self.model_dir, max_steps, learning_rate, per_batch)
        self.trainer.train_dataset = _dataset
        self.model.train()
        self.trainer.train()

    def trainOnDataset_and_save(self,_dataset:Dataset, max_steps, learning_rate, per_batch):
        print(f"training {self.model_dir}")
        self.trainer.args = new_training_arguments(self.model_dir, max_steps, learning_rate, per_batch)
        self.trainer.train_dataset = _dataset
        self.model.train()
        self.trainer.train()
        self.model.eval()
        self.save()

    def save(self):
        print(f"trainer.save_model({self.model_dir})")
        self.trainer.save_model(self.model_dir)
        print(f"tokenizer.save_pretrained({self.model_dir})")
        self.tokenizer.save_pretrained(self.model_dir)
        #print(f"model.save_pretrained({self.model_dir})")
        #self.model.save_pretrained(self.model_dir)
        self.model.eval()

class _sequence_classifier():
    def __init__(self, model_dir,_num_labels:int = 1,remove_unused_columns=False):
        self.model_dir = model_dir
        self._num_labels = _num_labels
        self.remove_unused_columns = remove_unused_columns
        self.trainer = None
        # Replace num_labels with the number of classes in your dataset
        self.model = AutoModelForSequenceClassification.from_pretrained(self.model_dir, num_labels=self._num_labels)
        self.tokenizer = AutoTokenizer.from_pretrained(self.model_dir)
        self.data_collator = DataCollatorForLanguageModeling(tokenizer=self.tokenizer, mlm=False)
        """
        self.training_args = TrainingArguments(
            output_dir=self.model_dir,
            learning_rate=2e-5,
            per_device_train_batch_size=1,
            num_train_epochs=1,  # Log every 10 steps
            disable_tqdm=False,  # Set to True to hide the bar
            report_to="none",
            weight_decay=0.01,
            fp16=True,
            remove_unused_columns=True,
        )
        """

    def setup_with_dataset(self,_dataset:Dataset, learning_rate=5e-5):
        del self.trainer
        self.trainer = Trainer(
            data_collator= self.data_collator,
            model=self.model,
            args=new_training_arguments(self.model_dir,remove_unused_columns=self.remove_unused_columns),
            train_dataset=_dataset,
        )
        self.model.train()
        return self

    def start_training(self):
        print(f"training {self.model_dir}")
        _train_start_time = time.time()
        self.trainer.train()
        self.trainer.save_model(self.model_dir)
        self.tokenizer.save_pretrained(self.model_dir)
        self.model.save_pretrained(self.model_dir)
        printTotalRuntime(_train_start_time, f"training {self.model_dir}")


class _model_sfftrainer():
    def __init__(self,model, target_modules,tokenizer,tokenized_dataset, dataset_text_field, model_dir):
        global device, _use_cpu, _fp16, _bf16
        self.model_dir = model_dir
        self.model = model
        self.target_modules = target_modules
        self.tokenizer = tokenizer
        self.tokenized_dataset = tokenized_dataset
        self.dataset_text_field = dataset_text_field
        self.peft_config = LoraConfig(
            r=16,
            lora_alpha=32,
            target_modules=self.target_modules,  # Add more for better quality
            lora_dropout=0.05,
            bias="none",
            task_type=TaskType.CAUSAL_LM
        )
        self.training_args = SFTConfig(
            use_cpu=_use_cpu,
            fp16=_fp16,
            bf16=_bf16,
            output_dir=self.model_dir,
            per_device_train_batch_size=2,
            gradient_accumulation_steps=4,
            max_length=1024,
            learning_rate=5e-4,
            max_steps=1,
            logging_steps=10,
            dataset_text_field = self.dataset_text_field,  # Point this to your processed text column
            save_strategy = "no",
            disable_tqdm = False,  # Set to True to hide the bar
            report_to = "none"
        )
        self.trainer = SFTTrainer(
            model=self.model,
            train_dataset=self.tokenized_dataset,
            peft_config=self.peft_config,
            processing_class=self.tokenizer,
            args=self.training_args,
        )

    def start_training(self):
        print(f"training {self.model_dir}")
        self.trainer.train()
        self.tokenizer.save_pretrained(self.model_dir)
        self.model.save_pretrained(self.model_dir)
        self.trainer.save_model(self.model_dir)


class __model_trainer():
    def __init__(self,model_dir,tokenized_dataset,remove_unused_columns=False):
        global device, _use_cpu, _fp16, _bf16
        self.model_dir = model_dir
        self.remove_unused_columns = remove_unused_columns
        self.model = AutoModelForCausalLM.from_pretrained(self.model_dir)
        self.tokenizer = AutoTokenizer.from_pretrained(self.model_dir)
        self.tokenized_dataset = tokenized_dataset
        self.data_collator = DataCollatorForLanguageModeling(tokenizer=self.tokenizer, mlm=False)

        self.training_args = TrainingArguments(
            output_dir=self.model_dir,
            do_train=False,         # Disable training loop
            do_eval=False,          # Disable evaluation during training
            do_predict=True,        # Enable prediction/inference mode
            learning_rate=2e-5,
            per_device_train_batch_size=1,
            num_train_epochs=1,
            weight_decay=0.01,
            use_cpu=_use_cpu,
            fp16=_fp16,
            bf16=_bf16,
            gradient_accumulation_steps=4,
            save_strategy="no",
            max_steps=1,
            logging_steps=10,  # Log every 10 steps
            disable_tqdm=False,  # Set to True to hide the bar
            report_to="none",
            remove_unused_columns=self.remove_unused_columns

        )
        #if quantized: self.trainer = Trainer(peft_config=self.peft_config, model=self.model, args=self.training_args,train_dataset=self.tokenized_dataset,)
        self.trainer = Trainer(model=self.model, args=self.training_args,train_dataset=self.tokenized_dataset, data_collator=self.data_collator)

    def start_training(self):
        self.model.train()
        print(f"training {self.model_dir}")
        self.trainer.train()
        print(f"tokenizer.save_pretrained({self.model_dir})")
        self.tokenizer.save_pretrained(self.model_dir)
        #self.model.save_pretrained(self.model_dir)
        print(f"trainer.save_model({self.model_dir})")
        self.trainer.save_model(self.model_dir)



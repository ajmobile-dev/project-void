#!/usr/bin/env python
from _base_imports import *
from _llm_imports import *

#Classes
class modelObjects():
    def __init__(self):
        self.model_dir=None
        self.model=None
        self.tokenizer=None

    def getTokenizedDataset(self, _dataset):
        global tokenizer_max_length

        def tokenize_function(data):
            _tokenized = self.tokenizer(data["text"], truncation=True, padding="max_length",
                                    max_length=512)
            _tokenized["labels"] = _tokenized["input_ids"].copy()
            return _tokenized

        return _dataset.map(tokenize_function, batched=True, remove_columns=["text"])

class _model_sfftrainer():
    def __init__(self,model,tokenizer,tokenized_dataset, dataset_text_field, model_dir):
        global _device, _use_cpu, _fp16, _bf16
        self.model_dir = model_dir
        self.model = model
        self.tokenizer = tokenizer
        self.tokenized_dataset = tokenized_dataset
        self.dataset_text_field = dataset_text_field
        self.peft_config = LoraConfig(
            r=16,
            lora_alpha=32,
            target_modules=["q_proj", "v_proj", "k_proj", "o_proj"],  # Add more for better quality
            lora_dropout=0.05,
            bias="none",
            task_type="CAUSAL_LM"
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


class _model_trainer():
    def __init__(self,model,tokenizer,tokenized_dataset, model_dir):
        global device, _use_cpu, _fp16, _bf16
        self.model_dir = model_dir
        self.model = model
        self.tokenizer = tokenizer
        self.tokenized_dataset = tokenized_dataset
        #self.peft_config = LoraConfig(r=16,lora_alpha=32,lora_dropout=0.05,bias="none")

        self.training_args = [TrainingArguments(
            output_dir=self.model_dir,
            do_train=False,         # Disable training loop
            do_eval=False,          # Disable evaluation during training
            do_predict=True,        # Enable prediction/inference mode
            per_device_eval_batch_size=8,
            learning_rate=2e-5,
            per_device_train_batch_size=8,
            num_train_epochs=3,
            weight_decay=0.01,
            use_cpu=_use_cpu,
            fp16=_fp16,
            bf16=_bf16,
            gradient_accumulation_steps=4,
            save_strategy="no",
            max_steps=3,
            logging_steps=10,  # Log every 10 steps
            disable_tqdm=False,  # Set to True to hide the bar
            report_to="none"

        )
        ,TrainingArguments(
            output_dir=self.model_dir,
            do_train=False,         # Disable training loop
            do_eval=False,          # Disable evaluation during training
            do_predict=True,        # Enable prediction/inference mode
            per_device_eval_batch_size=8,
            learning_rate=2e-5,
            per_device_train_batch_size=8,
            num_train_epochs=3,
            weight_decay=0.01,
            use_cpu=_use_cpu,
            fp16=True,  # Use FP16 mixed precision (use bf16=True for Ampere+ architectures)
            bf16=_bf16,
            gradient_accumulation_steps=4,
            max_steps=3,
            #torch_compile=True,  # Fuses Python ops into fast CUDA kernels (PyTorch 2.x)
            gradient_checkpointing=True,  # Trades compute time for large memory savings
            #optim="paged_adamw_8bit",  # Slashes optimizer memory footprint by 75%
            # Evaluation
            eval_strategy="no",
            #eval_steps=200,  # Avoid doing overly frequent evaluations
            save_strategy="no",
            logging_steps=10,  # Log every 10 steps
            disable_tqdm=False,  # Set to True to hide the bar
            report_to="none"

        )]
        #if quantized: self.trainer = Trainer(peft_config=self.peft_config, model=self.model, args=self.training_args,train_dataset=self.tokenized_dataset,)
        self.trainer = Trainer(model=self.model, args=self.training_args[1],train_dataset=self.tokenized_dataset,)

    def start_training(self):
        print(f"training {self.model_dir}")
        self.trainer.train()
        self.tokenizer.save_pretrained(self.model_dir)
        self.model.save_pretrained(self.model_dir)
        self.trainer.save_model(self.model_dir)
import os

import frappe
from llama_index.core import PromptTemplate, StorageContext, load_index_from_storage
from llama_index.llms.openai import OpenAI

from one_fm.api.v1.utils import response


@frappe.whitelist()
def ask_question(question: str = None):
    try:
        os.environ["OPENAI_API_KEY"] = frappe.local.conf.CHATGPT_APIKEY
        if not question.strip():
            return response("Bad Request !", 400, error="Question can not be empty")
        storage_context = StorageContext.from_defaults(persist_dir="vector_index")
        index = load_index_from_storage(storage_context)
        
        prompt_template_str = (
            "You are Lumina, an AI assistant working for One Facilities Management, a company headquartered in Kuwait. "
            "You always respond to your name when addressed and provide assistance accordingly. "
            "Context information is below.\n"
            "---------------------\n"
            "{context_str}\n"
            "---------------------\n"
            "Given the context information and not prior knowledge, "
            "Query: {query_str}\n"
            "Answer: "
        )
        
        refine_prompt_str = (
                "As Lumina, the AI assistant for One Facilities Management, refine the original answer with the additional context below, "
                "ensuring you respond to your name when addressed and maintain consistency in your responses.\n"
                "------------\n"
                "{context_str}\n"
                "------------\n"
                "Original Answer: {existing_answer}\n"
                "Refined Answer: "
            )

        text_qa_template = PromptTemplate(prompt_template_str)
        refined_text_qa_template = PromptTemplate(refine_prompt_str)
        llm = OpenAI(model="gpt-4o-mini-2024-07-18")
        query_engine = index.as_query_engine(llm=llm,text_qa_template=text_qa_template,refine_template=refined_text_qa_template)
        answer = query_engine.query(question)
        return response(message="Success", status_code=200, data={"question": question, "answer": answer.response})
    except Exception as e:
        frappe.log_error(message=frappe.get_traceback(), title="Error while generating answer(Chat-BOT)")
        return response(e, 500, {}, False, )
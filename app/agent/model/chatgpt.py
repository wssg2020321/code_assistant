from dotenv import load_dotenv
from langchain_openai import ChatOpenAI
load_dotenv(verbose=True)

llm_chatgpt = ChatOpenAI(model="gpt-4o-mini")
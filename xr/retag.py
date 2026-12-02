"""换了标签清单后，让 AI 把所有收藏重新起标题、摘要、打标签：python -m xr.retag
（只是把标记清掉，正在运行的服务一分钟内会自动开始重新处理）"""
from .store import Store

if __name__ == "__main__":
    print(f"已标记 {Store().reset_ai_all()} 条，服务会在一分钟内开始重新处理")

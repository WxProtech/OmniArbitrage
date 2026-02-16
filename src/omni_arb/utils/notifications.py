"""Notification utilities."""

import aiohttp
import logging
import json
from typing import Optional

logger = logging.getLogger(__name__)

async def send_feishu_message(webhook_url: str, title: str, content: str) -> bool:
    """
    Send a message to Feishu via webhook.
    
    Args:
        webhook_url: Feishu Webhook URL
        title: Message title
        content: Message content (text)
        
    Returns:
        bool: True if successful, False otherwise
    """
    if not webhook_url:
        logger.warning("Feishu webhook URL not provided.")
        return False
        
    payload = {
        "msg_type": "text",
        "content": {
            "text": f"{title}\n\n{content}"
        }
    }
    
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                webhook_url, 
                json=payload,
                headers={"Content-Type": "application/json"}
            ) as response:
                if response.status != 200:
                    logger.error(f"Feishu notification failed: {response.status}")
                    return False
                
                data = await response.json()
                if data.get("code") != 0:
                    logger.error(f"Feishu API error: {data}")
                    return False
                    
                return True
    except Exception as e:
        logger.error(f"Error sending Feishu notification: {e}")
        return False
